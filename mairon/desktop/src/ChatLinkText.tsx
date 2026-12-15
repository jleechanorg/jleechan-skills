import { chatLinkParts } from "./chatLinks";

export function ChatLinkText({ text }: { text: string }) {
  return chatLinkParts(text).map(({ text: label, href }, index) =>
    href ? (
      <a key={index} href={href} className="chat-message__external-link" target="_blank" rel="noopener noreferrer" referrerPolicy="no-referrer">
        {label}
      </a>
    ) : label,
  );
}
