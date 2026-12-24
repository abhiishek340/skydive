import Foundation

/// The app's interface text in the user's language (T10.6, upstream #159).
///
/// A Swift table keyed by the English text, not a String Catalog: the app is
/// built with SwiftPM and assembled by macos/scripts/bundle.sh, and a SwiftPM
/// resource bundle in the signed .app would need packaging changes (its
/// generated accessor stops the app when the bundle is missing). English is
/// the source and the fallback; a test fails when a shipped language misses a
/// string. The translations were written for SkyDive and await review by
/// native speakers (backlog P-23).
public enum Strings {
    /// Languages with a complete table, besides English.
    public static let languages = ["es", "fr"]

    /// Every English string the covered views use: each shipped language must have all of them.
    public static let keys: [String] = [
        "Allow", "Answer", "Ask SkyDive", "Ask SkyDive…", "Ask SkyDive (Dry Run)…", "Cancel", "Change…", "Copy Answer",
        "Dismiss Answer",
        "Insert Answer", "Show All in History", "Connecting…", "Copy", "Dismiss", "Download…", "Hands-Free", "Hands-free",
        "History…", "Hold to talk from any app", "Insert", "Later", "Listening", "Live", "More", "OK",
        "Open Settings…", "Other…", "Quit SkyDive", "Recent", "Remove", "Retry", "Settings…", "Show All", "Stop",
        "Stop listening", "Stop task", "Stop watching", "Talk", "Talk while it watches and acts",
        "Talk without a key", "Turn off Hands-Free", "Turn off Live", "Type into the field you were in", "Up Next",
        "Watching", "SkyDive can't read other apps. Turn on Accessibility for SkyDive",
        "SkyDive can't see your screen. Turn on Screen Recording for SkyDive",
    ]

    static let table: [String: [String: String]] = [
        "es": [
            "SkyDive can't read other apps. Turn on Accessibility for SkyDive":
                "SkyDive no puede leer otras apps. Activa Accesibilidad para SkyDive",
            "SkyDive can't see your screen. Turn on Screen Recording for SkyDive":
                "SkyDive no puede ver tu pantalla. Activa Grabación de pantalla para SkyDive",
            "Allow": "Permitir", "Answer": "Respuesta", "Ask SkyDive": "Pide algo a SkyDive", "Cancel": "Cancelar",
            "Copy Answer": "Copiar la respuesta", "Dismiss Answer": "Descartar la respuesta",
            "Insert Answer": "Insertar la respuesta", "Show All in History": "Mostrar todo en el historial",
            "Ask SkyDive…": "Pide algo a SkyDive…",
            "Ask SkyDive (Dry Run)…": "Pide algo a SkyDive (Dry Run)…", "Change…": "Cambiar…", "Connecting…": "Conectando…",
            "Copy": "Copiar", "Dismiss": "Descartar", "Download…": "Descargar…", "Hands-Free": "Manos libres",
            "Hands-free": "Manos libres", "History…": "Historial…",
            "Hold to talk from any app": "Mantén pulsado para hablar desde cualquier app", "Insert": "Insertar",
            "Later": "Más tarde", "Listening": "Escuchando", "Live": "En vivo", "More": "Más", "OK": "OK",
            "Open Settings…": "Abrir Ajustes…", "Other…": "Otro…", "Quit SkyDive": "Salir de SkyDive",
            "Recent": "Recientes", "Remove": "Quitar", "Retry": "Reintentar", "Settings…": "Ajustes…",
            "Show All": "Mostrar todo", "Stop": "Detener", "Stop listening": "Dejar de escuchar",
            "Stop task": "Detener la tarea", "Stop watching": "Dejar de vigilar", "Talk": "Hablar",
            "Talk while it watches and acts": "Habla mientras mira y actúa",
            "Talk without a key": "Habla sin pulsar ninguna tecla", "Turn off Hands-Free": "Desactivar manos libres",
            "Turn off Live": "Desactivar En vivo",
            "Type into the field you were in": "Escribe en el campo donde estabas", "Up Next": "A continuación",
            "Watching": "Vigilando",
        ],
        "fr": [
            "SkyDive can't read other apps. Turn on Accessibility for SkyDive":
                "SkyDive ne peut pas lire les autres apps. Activez Accessibilité pour SkyDive",
            "SkyDive can't see your screen. Turn on Screen Recording for SkyDive":
                "SkyDive ne peut pas voir votre écran. Activez Enregistrement de l’écran pour SkyDive",
            "Allow": "Autoriser", "Answer": "Réponse", "Ask SkyDive": "Demandez à SkyDive", "Cancel": "Annuler",
            "Copy Answer": "Copier la réponse", "Dismiss Answer": "Ignorer la réponse",
            "Insert Answer": "Insérer la réponse", "Show All in History": "Tout afficher dans l’historique",
            "Ask SkyDive…": "Demandez à SkyDive…",
            "Ask SkyDive (Dry Run)…": "Demandez à SkyDive (Dry Run)…", "Change…": "Modifier…", "Connecting…": "Connexion…",
            "Copy": "Copier", "Dismiss": "Ignorer", "Download…": "Télécharger…", "Hands-Free": "Mains libres",
            "Hands-free": "Mains libres", "History…": "Historique…",
            "Hold to talk from any app": "Maintenez pour parler depuis n’importe quelle app", "Insert": "Insérer",
            "Later": "Plus tard", "Listening": "À l’écoute", "Live": "En direct", "More": "Plus", "OK": "OK",
            "Open Settings…": "Ouvrir les Réglages…", "Other…": "Autre…", "Quit SkyDive": "Quitter SkyDive",
            "Recent": "Récents", "Remove": "Retirer", "Retry": "Réessayer", "Settings…": "Réglages…",
            "Show All": "Tout afficher", "Stop": "Arrêter", "Stop listening": "Arrêter l’écoute",
            "Stop task": "Arrêter la tâche", "Stop watching": "Arrêter la surveillance", "Talk": "Parler",
            "Talk while it watches and acts": "Parlez pendant qu’il observe et agit",
            "Talk without a key": "Parlez sans toucher le clavier", "Turn off Hands-Free": "Désactiver mains libres",
            "Turn off Live": "Désactiver En direct",
            "Type into the field you were in": "Saisir dans le champ où vous étiez", "Up Next": "À suivre",
            "Watching": "Surveillance",
        ],
    ]

    /// The user's first preferred language with a table ("es-MX" -> "es"), else English.
    public static func language(preferred: [String] = Locale.preferredLanguages) -> String {
        for tag in preferred {
            let code = String(tag.prefix { $0 != "-" && $0 != "_" }).lowercased()
            if code == "en" { return "en" }
            if languages.contains(code) { return code }
        }
        return "en"
    }

    /// The language the app shows. Set once at launch; UI snapshots switch
    /// it to render the Spanish and French popover.
    nonisolated(unsafe) public static var current = language()

    /// `english` in `language`, or the English text itself.
    public static func text(_ english: String, language: String = current) -> String {
        table[language]?[english] ?? english
    }
}

/// The interface text for `english` in the user's language (Strings).
public func L(_ english: String) -> String { Strings.text(english) }
