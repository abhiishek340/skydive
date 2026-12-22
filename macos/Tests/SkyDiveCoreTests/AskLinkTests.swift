import Foundation
import Testing
@testable import SkyDiveCore

/// T11.2: a link fills the request box; it never carries anything else.
@Suite struct AskLinkTests {
    func req(_ s: String) -> String? { URL(string: s).flatMap(AskLink.request(from:)) }

    @Test func aLinkCarriesOneRequest() {
        #expect(req("skydive://ask?text=open%20my%20mail") == "open my mail")
        #expect(req("SKYDIVE://ASK?text=scroll+down") == "scroll+down")  // + is a plus in a query, kept as written
        #expect(req("skydive://ask?text=%20%20next%20tab%20") == "next tab")
    }

    @Test func anythingElseIsRefused() {
        #expect(req("skydive://run?text=open%20mail") == nil)  // there is no run action
        #expect(req("https://ask?text=hi") == nil)
        #expect(req("skydive://ask") == nil)
        #expect(req("skydive://ask?text=%20") == nil)
        #expect(req("skydive://ask?text=line%0Abreak") == nil)
        #expect(req("skydive://ask?text=tab%09here") == nil)
        let long = String(repeating: "a", count: AskLink.maxCharacters + 1)
        #expect(req("skydive://ask?text=\(long)") == nil)
        #expect(req("skydive://ask?text=" + String(repeating: "a", count: AskLink.maxCharacters)) != nil)
    }
}
