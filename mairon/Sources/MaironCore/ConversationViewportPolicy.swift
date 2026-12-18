/// Controls automatic transcript motion separately from explicit sends and navigation.
public struct ConversationViewportPolicy: Sendable {
    public enum Update: Equatable, Sendable { case keepPosition, positionInitialTail, followVisibleTail }

    private var hasPositioned = false

    public init() {}

    public mutating func beginVisit() { hasPositioned = false }
    public mutating func readerDidNavigate() { hasPositioned = true }

    public mutating func contentChanged(hasRows: Bool, nearTail: Bool, focused: Bool, active: Bool) -> Update {
        guard hasRows, !focused, active else { return .keepPosition }
        if !hasPositioned {
            hasPositioned = true
            return .positionInitialTail
        }
        return nearTail ? .followVisibleTail : .keepPosition
    }

    public static func isNearTail(tailY: Double?, viewportHeight: Double) -> Bool {
        guard let tailY, tailY.isFinite, viewportHeight.isFinite, viewportHeight > 0 else { return false }
        return tailY >= 0 && tailY - viewportHeight <= 24
    }
}
