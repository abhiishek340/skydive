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
        "Allow", "Answer", "Ask SkyDive to do something", "Cancel", "Change", "Connecting", "Copy", "Dismiss", "Download…",
        "Hands-free", "Hands-free listening", "History", "Hold", "Insert", "Later", "Listening",
        "Listening and watching", "Live", "Live mode", "Next", "Not connected", "Not reachable", "Now",
        "Nothing yet. Ask for something above.", "OK", "Other models", "Quit", "Ready", "Recent", "Retry",
        "Remove", "See all", "Settings", "Stop", "Stop listening", "Stop task", "Talk", "Talk while it watches and acts",
        "Talk without a key", "to talk from any app", "Watching",
    ]

    static let table: [String: [String: String]] = [
        "es": [
            "Allow": "Permitir", "Answer": "Respuesta", "Ask SkyDive to do something": "Pide algo a SkyDive", "Change": "Cambiar",
            "Cancel": "Cancelar", "Watching": "Vigilando",
            "Connecting": "Conectando", "Copy": "Copiar", "Dismiss": "Descartar", "Download…": "Descargar…",
            "Hands-free": "Manos libres", "Hands-free listening": "Escucha manos libres", "History": "Historial",
            "Hold": "Mantén", "Insert": "Insertar", "Later": "Más tarde", "Listening": "Escuchando",
            "Listening and watching": "Escuchando y mirando", "Live": "En vivo", "Live mode": "Modo en vivo",
            "Next": "Después", "Not connected": "Sin conexión", "Not reachable": "No disponible", "Now": "Ahora",
            "Remove": "Quitar",
            "Nothing yet. Ask for something above.": "Nada todavía. Pide algo arriba.", "OK": "OK",
            "Other models": "Otros modelos", "Quit": "Salir", "Ready": "Listo", "Recent": "Recientes",
            "Retry": "Reintentar", "See all": "Ver todo", "Settings": "Ajustes", "Stop": "Detener",
            "Stop listening": "Dejar de escuchar", "Stop task": "Detener la tarea", "Talk": "Hablar",
            "Talk while it watches and acts": "Habla mientras mira y actúa",
            "Talk without a key": "Habla sin pulsar ninguna tecla", "to talk from any app": "para hablar desde cualquier app",
        ],
        "fr": [
            "Allow": "Autoriser", "Answer": "Réponse", "Ask SkyDive to do something": "Demandez quelque chose à SkyDive",
            "Cancel": "Annuler", "Watching": "Surveillance",
            "Change": "Modifier", "Connecting": "Connexion…", "Copy": "Copier", "Dismiss": "Ignorer",
            "Download…": "Télécharger…", "Hands-free": "Mains libres", "Hands-free listening": "Écoute mains libres",
            "History": "Historique", "Hold": "Maintenez", "Insert": "Insérer", "Later": "Plus tard",
            "Listening": "À l’écoute", "Listening and watching": "Écoute et observe", "Live": "En direct",
            "Live mode": "Mode en direct", "Next": "Ensuite", "Not connected": "Non connecté",
            "Not reachable": "Injoignable", "Remove": "Retirer",
            "Now": "Maintenant", "Nothing yet. Ask for something above.": "Rien pour l’instant. Demandez quelque chose ci-dessus.",
            "OK": "OK", "Other models": "Autres modèles", "Quit": "Quitter", "Ready": "Prêt", "Recent": "Récents",
            "Retry": "Réessayer", "See all": "Tout voir", "Settings": "Réglages", "Stop": "Arrêter",
            "Stop listening": "Arrêter l’écoute", "Stop task": "Arrêter la tâche", "Talk": "Parler",
            "Talk while it watches and acts": "Parlez pendant qu’il observe et agit",
            "Talk without a key": "Parlez sans toucher le clavier", "to talk from any app": "pour parler depuis n’importe quelle app",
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

    public static let current = language()

    /// `english` in `language`, or the English text itself.
    public static func text(_ english: String, language: String = current) -> String {
        table[language]?[english] ?? english
    }
}

/// The interface text for `english` in the user's language (Strings).
public func L(_ english: String) -> String { Strings.text(english) }
