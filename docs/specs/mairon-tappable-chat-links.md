# Tappable HTTPS links in Mairon chat

## Outcome
Open a link from an outgoing message or a reply in the system browser when the user taps it.

## Non-goals
No automatic web requests, previews, URL logging, new link schemes, message sends, or changes to stored chat text.

## Acceptance
Explicit HTTPS links in rendered messages and replies are underlined and actionable. Surrounding punctuation and original text remain intact. Unsafe, malformed, and credentialed destinations stay text. A truncated history row stays plain until the full message is available. Reading or scrolling does not open a URL.

## User story
As someone reading a Mairon reply, I can open its link without copying it out of the app.

## Proof plan
Run Swift and desktop parser tests with synthetic URLs. Show outgoing and incoming links in desktop and iOS fixtures. Verify navigation happens on tap only; use local or intercepted browser navigation for evidence.

## Mock
`Read (https://example.invalid/message).` displays as one sentence with only the URL underlined.

## Risk
The app opens external sites only on a link activation. Validate the scheme at rendering, keep the Mac shell's HTTPS-only policy, and do not use production URLs in tests.
