import AudioToolbox
import AVFoundation
import Combine
import Foundation

/// Converts any PCM buffer to 24 kHz mono 16-bit little-endian samples.
public final class PCMConverter {
    public static let outputFormat = AVAudioFormat(commonFormat: .pcmFormatInt16, sampleRate: 24_000, channels: 1, interleaved: true)!
    let converter: AVAudioConverter

    public init?(from input: AVAudioFormat) {
        guard let c = AVAudioConverter(from: input, to: Self.outputFormat) else { return nil }
        // A discrete microphone layout has no speaker positions for a mono
        // downmix. Core Audio may return full buffers of zeros in that case.
        // Take the first input channel, leaving standard layouts unchanged.
        if input.channelCount > 1,
           input.channelLayout?.layoutTag == (kAudioChannelLayoutTag_DiscreteInOrder | input.channelCount) {
            c.channelMap = [0]
        }
        converter = c
    }

    public func convert(_ buffer: AVAudioPCMBuffer) -> [Int16] {
        let ratio = Self.outputFormat.sampleRate / buffer.format.sampleRate
        let capacity = AVAudioFrameCount(Double(buffer.frameLength) * ratio + 32)
        guard let out = AVAudioPCMBuffer(pcmFormat: Self.outputFormat, frameCapacity: capacity) else { return [] }
        var fed = false
        var err: NSError?
        converter.convert(to: out, error: &err) { _, status in
            if fed {
                status.pointee = .noDataNow
                return nil
            }
            fed = true
            status.pointee = .haveData
            return buffer
        }
        guard err == nil, let p = out.int16ChannelData else { return [] }
        return Array(UnsafeBufferPointer(start: p[0], count: Int(out.frameLength)))
    }
}

/// Collects samples and emits fixed-size chunks (default 40 ms at 24 kHz).
public struct PCMChunker {
    public let samplesPerChunk: Int
    var pending: [Int16] = []

    public init(chunkMs: Int = 40, sampleRate: Int = 24_000) {
        precondition((20...40).contains(chunkMs), "chunks are 20-40 ms")
        samplesPerChunk = sampleRate * chunkMs / 1000
    }

    /// Little-endian PCM16 chunks ready to send.
    public mutating func push(_ samples: [Int16]) -> [Data] {
        pending += samples
        var out: [Data] = []
        while pending.count >= samplesPerChunk {
            let chunk = pending.prefix(samplesPerChunk)
            pending.removeFirst(samplesPerChunk)
            out.append(Self.littleEndian(Array(chunk)))
        }
        return out
    }

    public mutating func flush() -> Data? {
        guard !pending.isEmpty else { return nil }
        defer { pending.removeAll() }
        return Self.littleEndian(pending)
    }

    public static func littleEndian(_ s: [Int16]) -> Data {
        var d = Data(capacity: s.count * 2)
        for v in s {
            let u = UInt16(bitPattern: v)
            d.append(UInt8(u & 0xFF))
            d.append(UInt8(u >> 8))
        }
        return d
    }
}

/// RMS level in 0...1 (dBFS -50...0 mapped linearly), drives the listening rings.
public enum AudioLevel {
    public static func rms(_ s: [Int16]) -> Double {
        guard !s.isEmpty else { return 0 }
        var sum = 0.0
        for v in s { let f = Double(v) / 32768; sum += f * f }
        return (sum / Double(s.count)).squareRoot()
    }

    public static func level(_ s: [Int16]) -> Double {
        let r = rms(s)
        guard r > 0 else { return 0 }
        let db = 20 * log10(r)
        return min(1, max(0, (db + 50) / 50))
    }
}

/// Request access without opening an audio stream.
@MainActor
public final class MicrophonePermission: ObservableObject {
    @Published public private(set) var status: AVAuthorizationStatus
    @Published public private(set) var requesting = false
    private let readStatus: () -> AVAuthorizationStatus
    private let request: () async -> Bool

    public convenience init() {
        self.init(readStatus: { MicStreamer.permission },
                  request: { await AVCaptureDevice.requestAccess(for: .audio) })
    }

    init(readStatus: @escaping () -> AVAuthorizationStatus, request: @escaping () async -> Bool) {
        self.readStatus = readStatus
        self.request = request
        status = readStatus()
    }

    public func refresh() {
        let current = readStatus()
        if current != status { status = current }
    }

    public func resolve(openSettings: () -> Void) async {
        guard !requesting else { return }
        refresh()
        guard status == .notDetermined else {
            openSettings()
            return
        }
        requesting = true
        defer { requesting = false }
        _ = await request()
        refresh()
    }
}

/// The microphone as the app uses it: `MicStreamer`, or a fake in tests that
/// hands over chunks without opening a microphone. `stop` delivers the last
/// chunks through `onChunk` before it returns.
public protocol MicInput: AnyObject {
    var onChunk: ((Data) -> Void)? { get set }
    var onLevel: ((Double) -> Void)? { get set }
    var deviceID: UInt32? { get set }
    func start() throws
    func stop()
}

/// Microphone -> 24 kHz mono PCM16 chunks. Starting it opens the mic (and may
/// prompt for permission); nothing starts it until the user holds the talk key.
///
/// The audio thread only converts and chunks, on `work`; levels and chunks
/// reach `onLevel` and `onChunk` on the main thread, in the order the audio
/// came in. `stop` hands over every chunk not yet delivered, then the tail,
/// before it returns, so the brain gets them all before the end of the
/// utterance (B-M4).
public final class MicStreamer: MicInput {
    let engine = AVAudioEngine()
    /// Converting and chunking, one buffer at a time.
    let work = DispatchQueue(label: "skydive.mic")
    var converter: PCMConverter?  // on `work`
    var chunker = PCMChunker()  // on `work`
    /// False once `stop` took the tail: a buffer still in flight is dropped. On `work`.
    var accepting = true
    /// Converted output for the main thread, oldest first.
    private var outbox: [Output] = []
    private let outboxLock = NSLock()
    enum Output {
        case level(Double)
        case chunk(Data)
    }
    /// Called on the main thread.
    public var onChunk: ((Data) -> Void)?
    /// Called on the main thread.
    public var onLevel: ((Double) -> Void)?
    public private(set) var running = false
    /// Core Audio device to open; nil = the system default input.
    public var deviceID: UInt32?

    public init() {}

    public enum MicError: Error, LocalizedError, Equatable {
        case noInput
        public var errorDescription: String? { "No microphone. Connect one, or choose another in Settings." }
    }

    /// A tap needs a real format: a sample rate and at least one channel.
    static func usableInput(sampleRate: Double, channels: AVAudioChannelCount) -> Bool {
        sampleRate.isFinite && sampleRate > 0 && channels > 0
    }

    public static var permission: AVAuthorizationStatus { AVCaptureDevice.authorizationStatus(for: .audio) }

    public func start() throws {
        guard !running else { return }
        let input = engine.inputNode
        if var id = deviceID, let unit = input.audioUnit {
            // A device that vanished since Settings listed it: keep the default.
            _ = AudioUnitSetProperty(unit, kAudioOutputUnitProperty_CurrentDevice, kAudioUnitScope_Global, 0,
                                     &id, UInt32(MemoryLayout<UInt32>.size))
        }
        let fmt = input.outputFormat(forBus: 0)
        // No input device (or one that vanished): a 0 Hz or 0-channel format.
        // installTap raises an Objective-C exception on it, which Swift cannot
        // catch and which ends the app; refuse with an error instead.
        guard Self.usableInput(sampleRate: fmt.sampleRate, channels: fmt.channelCount) else {
            throw MicError.noInput
        }
        work.sync {
            converter = PCMConverter(from: fmt)
            accepting = true
        }
        input.installTap(onBus: 0, bufferSize: 1024, format: fmt) { [weak self] buf, _ in self?.handle(buf) }
        do {
            try engine.start()
        } catch {
            // Left in place, this tap makes the next start install a second
            // one on bus 0, and AVAudioEngine raises an uncaught exception.
            input.removeTap(onBus: 0)
            throw error
        }
        running = true
    }

    public func stop() {
        guard running else { return }
        engine.inputNode.removeTap(onBus: 0)
        engine.stop()
        running = false
        finishChunks()
    }

    /// Main thread, once no more audio comes: delivers what is still waiting,
    /// then the last partial chunk, before it returns.
    func finishChunks() {
        let tail: Data? = work.sync {
            accepting = false
            return chunker.flush()
        }
        deliver()
        if let tail { onChunk?(tail) }
    }

    /// The audio thread's tap. Public so tests can feed generated buffers
    /// without a microphone, from any thread.
    public func handle(_ buf: AVAudioPCMBuffer) {
        let queued: Bool = work.sync {
            guard accepting else { return false }
            if converter == nil { converter = PCMConverter(from: buf.format) }
            guard let samples = converter?.convert(buf), !samples.isEmpty else { return false }
            let out = [Output.level(AudioLevel.level(samples))] + chunker.push(samples).map(Output.chunk)
            outboxLock.withLock { outbox += out }
            return true
        }
        if queued { DispatchQueue.main.async { [weak self] in self?.deliver() } }
    }

    /// Main thread: hands over everything converted so far, oldest first.
    public func deliver() {
        let out: [Output] = outboxLock.withLock {
            defer { outbox.removeAll() }
            return outbox
        }
        for o in out {
            switch o {
            case .level(let l): onLevel?(l)
            case .chunk(let c): onChunk?(c)
            }
        }
    }
}
