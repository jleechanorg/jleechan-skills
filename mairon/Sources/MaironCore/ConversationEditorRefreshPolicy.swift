public enum ConversationEditorRefreshPolicy {
    public static func shouldHydrate(focused: Bool, liveScope: String?, requestedScope: String) -> Bool {
        !focused || liveScope != requestedScope
    }

    public static func mayFollowTail(focused: Bool) -> Bool {
        !focused
    }
}
