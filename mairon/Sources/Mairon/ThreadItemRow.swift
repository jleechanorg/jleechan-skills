import MaironCore
import SwiftUI

/// One message of the whole Instinct conversation: typed in Messages, on another device, or sent by Mairon.
struct ThreadItemRow: View {
    let item: ThreadItem
    /// The peer's answer to this Mairon turn is in the thread, so no delivery status applies any more.
    var answered = false
    var quoteLoaded = false
    var showQuote = true
    var onQuote: (String) -> Void = { _ in }

    var body: some View {
        VStack(alignment: item.fromMe ? .trailing : .leading, spacing: 4) {
            if showQuote, let quote = item.replyTo {
                quoteHeader(quote)
            }
            if item.retracted {
                Text("Message unsent").font(.callout.italic()).foregroundStyle(.secondary)
                    .accessibilityIdentifier("thread-retracted-\(item.guid)")
            } else if item.isAgentRequest, let text = item.text {
                agentRequest(text)
            } else if let text = item.text, !text.isEmpty {
                if item.fromMe {
                    HStack {
                        Spacer(minLength: 40)
                        messageContent(text)
                            .font(.body).foregroundStyle(.white)
                            .padding(.horizontal, 15).padding(.vertical, 10)
                            .background(Color.accentColor, in: RoundedRectangle(cornerRadius: 21, style: .continuous))
                    }
                } else {
                    messageContent(text).font(.body)
                        .padding(.trailing, 36)
                }
            }
            if !item.attachments.isEmpty && !item.retracted {
                ThreadMedia(
                    lane: "instinct",
                    itemGUID: item.guid,
                    attachments: item.attachments.map { ChatMedia(id: $0.id, kind: $0.kind) }
                )
                .frame(maxWidth: 260, alignment: item.fromMe ? .trailing : .leading)
            }
            if !item.reactions.isEmpty && !item.retracted {
                reactionChips
            }
            footer
        }
        .frame(maxWidth: .infinity, alignment: item.fromMe ? .trailing : .leading)
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("thread-item-\(item.guid)")
    }

    @State private var agentRequestExpanded = false

    /// Collapsed by default so the owner's own messages stay in front; the full request is one tap away.
    @ViewBuilder private func agentRequest(_ text: String) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Button {
                withAnimation(.easeInOut(duration: 0.15)) { agentRequestExpanded.toggle() }
            } label: {
                HStack(spacing: 6) {
                    Image(systemName: agentRequestExpanded ? "chevron.down" : "chevron.right").font(.caption2)
                    Text("Agent request").font(.caption.weight(.semibold))
                    if !agentRequestExpanded {
                        Text(item.agentRequestPreview).font(.caption).lineLimit(1).truncationMode(.tail)
                    }
                    Spacer(minLength: 0)
                }
                .foregroundStyle(.secondary)
            }
            .buttonStyle(.plain)
            .accessibilityLabel(agentRequestExpanded ? "Hide agent request" : "Show agent request")
            .accessibilityIdentifier("thread-agent-request-toggle-\(item.guid)")
            if agentRequestExpanded {
                messageContent(text).font(.footnote).foregroundStyle(.secondary)
                    .accessibilityIdentifier("thread-agent-request-body-\(item.guid)")
            }
        }
        .padding(.horizontal, 12).padding(.vertical, 8)
        .background(.quaternary, in: RoundedRectangle(cornerRadius: 12, style: .continuous))
        .frame(maxWidth: 300, alignment: .leading)
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("thread-agent-request-\(item.guid)")
    }

    @ViewBuilder private func messageContent(_ text: String) -> some View {
        if item.truncated {
            Text(text).textSelection(.enabled)
        } else {
            ChatLinkedMessage(message: text)
        }
    }

    private func quoteHeader(_ quote: ThreadQuote) -> some View {
        let label = Label(quote.excerpt ?? "Earlier message", systemImage: "arrow.turn.up.left")
            .font(.caption).foregroundStyle(.secondary).lineLimit(2)
        return Group {
            if quoteLoaded {
                Button { onQuote(quote.guid) } label: { label }.buttonStyle(.plain)
            } else {
                label
            }
        }
        .accessibilityIdentifier("thread-quote-\(item.guid)")
    }

    private var reactionChips: some View {
        let groups = Dictionary(grouping: item.reactions, by: { Self.symbol($0) })
        return HStack(spacing: 6) {
            ForEach(groups.keys.sorted(), id: \.self) { symbol in
                Text(groups[symbol]!.count > 1 ? "\(symbol) \(groups[symbol]!.count)" : symbol)
                    .font(.caption)
                    .padding(.horizontal, 8).padding(.vertical, 3)
                    .background(.quaternary, in: Capsule())
            }
        }
        .accessibilityElement(children: .combine)
        .accessibilityIdentifier("thread-reactions-\(item.guid)")
    }

    @ViewBuilder private var footer: some View {
        if item.origin == "mairon", item.fromMe, !item.retracted, !answered, let state = item.turn?.state {
            switch state {
            case "pending":
                Text("Sent · awaiting reply").font(.caption).foregroundStyle(.secondary)
            case "uncertain":
                Text("Delivery uncertain").font(.caption).foregroundStyle(.orange)
            default: EmptyView()
            }
        }
        if item.edited && !item.retracted {
            Text("Edited").font(.caption2).foregroundStyle(.secondary)
        }
        if item.truncated {
            Text("Long message shortened").font(.caption2).foregroundStyle(.secondary)
        }
    }

    private static func symbol(_ reaction: ThreadReaction) -> String {
        switch reaction.type {
        case "love": return "\u{2764}\u{FE0F}"
        case "like": return "\u{1F44D}"
        case "dislike": return "\u{1F44E}"
        case "laugh": return "\u{1F602}"
        case "emphasis": return "\u{203C}\u{FE0F}"
        case "question": return "\u{2753}"
        default: return reaction.emoji ?? "\u{2022}"
        }
    }
}
