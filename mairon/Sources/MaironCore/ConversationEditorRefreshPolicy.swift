public enum ConversationEditorRefreshPolicy {
    // A displayed startup cache may describe a different recipient revision. It is read-only.
    public static func mayEditDraft(hasLane: Bool, hasValidatedClient: Bool, isFixture: Bool = false) -> Bool {
        hasLane && (hasValidatedClient || isFixture)
    }

    public static func shouldHydrate(focused: Bool, liveScope: String?, requestedScope: String) -> Bool {
        !focused || liveScope != requestedScope
    }

    public static func mayFollowTail(focused: Bool) -> Bool {
        !focused
    }
}
