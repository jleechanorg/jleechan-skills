import Foundation

public struct Conversation: Sendable {
    public enum Status: Equatable, Sendable {
        case empty, ready, offline, denied, ambiguous(String)
    }

    public enum Resolution: Sendable { case attach, create }
    public enum Delivery: Equatable, Sendable { case pending, accepted }
    public enum StopStatus: Equatable, Sendable { case none, requested, confirmed }

    public struct Message: Identifiable, Sendable {
        public let id: String
        public let text: String
        public fileprivate(set) var delivery: Delivery
    }

    public private(set) var messages: [Message] = []
    public private(set) var workID: String?
    public private(set) var stopStatus = StopStatus.none
    private var denied = false
    private var offline = false
    private var offer: String?

    public var status: Status {
        if denied { return .denied }
        if let offer { return .ambiguous(offer) }
        if offline { return .offline }
        return workID == nil && messages.isEmpty ? .empty : .ready
    }

    public init() {}

    public mutating func enqueue(id: String, text: String) {
        guard !denied, offer == nil, !id.isEmpty,
              !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
              !messages.contains(where: { $0.id == id }) else { return }
        messages.append(Message(id: id, text: text, delivery: .pending))
    }

    public mutating func acknowledge(id: String) {
        guard !denied, let index = messages.firstIndex(where: { $0.id == id }) else { return }
        messages[index].delivery = .accepted
    }

    public mutating func setOffline(_ value: Bool) { offline = value }
    public mutating func setAccessDenied() { denied = true }

    public mutating func offerExisting(workID: String) {
        guard !denied, !workID.isEmpty else { return }
        offer = workID
    }

    public mutating func resolve(_ resolution: Resolution) {
        guard !denied, let offered = offer else { return }
        offer = nil
        switch resolution {
        case .attach: attach(workID: offered)
        case .create:
            workID = nil
            stopStatus = .none
        }
    }

    public mutating func attach(workID: String) {
        guard !denied, !workID.isEmpty else { return }
        if self.workID != workID { stopStatus = .none }
        self.workID = workID
    }

    @discardableResult
    public mutating func requestStop(workID: String) -> Bool {
        guard !denied, offer == nil, self.workID == workID, stopStatus == .none else { return false }
        stopStatus = .requested
        return true
    }

    public mutating func confirmStop(workID: String) {
        guard !denied, self.workID == workID, stopStatus == .requested else { return }
        stopStatus = .confirmed
    }
}
