# Internal TestFlight release

## Outcome
One tested Mairon commit produces one internal-only iOS build. Keep the exported IPA and Apple signing files private. The release record ties the verified bytes to a Git revision and an Apple build.

## Non-goals
No public distribution, tester invitations, device installation, repository-to-repository credential transfer or automatic release on push. Only the release owner dispatches the existing workflow on main.

## Operator story
The release owner can inspect signing prerequisites before archiving and reconcile an uncertain upload without submitting a second copy. There is no change to the app's user interface.

## Acceptance
Use a full tested first-parent commit on main. Its position on the protected branch gives it a stable build number even if a prior upload is still processing. If that number is not above every visible Apple build, the run stops. Confirm independent review and the complete native feature set, including iPad orientations, before release. Check the protected Apple team's cloud distribution access separately. Access to the app or a profile cannot establish that permission.

Run **preflight** to read the exact app, bundle, active App Store profile and build inventory. This operation never archives or uploads. If it fails, correct the reported signing or app prerequisite before continuing. Confirm the operator has verified cloud signing only when there is current evidence for that team and key.

Run **release** once. Require the archive identity and the exported signed app to match the selected revision, marketing version, fresh build number and bundle. Verify distribution signing, team, iPad support and disabled debugging. Keep the checksum and pre-upload manifest. A successful release requires Apple to report the exact build as valid and internal-only.

## Proof plan
Run actionlint and the two offline release test files. Exercise Apple preflight in the protected environment. For a real candidate retain the run URL, release manifest, verified IPA checksum and Apple build record. Offline signing fixtures cannot demonstrate cloud permissions or processing.

## Mock exemption
This changes a manually dispatched release job with no new rendered surface. Synthetic fixtures exercise the parser, signature checks, build selection and ambiguous-upload behavior.

## Processing evidence
The submission manifest is saved before processing checks. The workflow requires an Apple delivery UUID and an App Store Connect upload with the same ID linked to the exact build. If Apple does not expose that link, the outcome stays unconfirmed even if an unrelated build has the same version and number. Do not substitute a nearby timestamp or resubmit to obtain a better receipt.

## Risk and recovery
An interrupted upload can still reach Apple. A reservation is a stop signal, not evidence that Apple received the build. Never rerun a release to inspect its status. Use **reconcile** with the original SHA and GitHub release run ID. It reads that run's manifest and requires the original upload acknowledgment before attributing an Apple record to those bytes. A missing receipt or an unacknowledged upload needs manual Apple reconciliation. Retain the original receipt as the source and hash binding. Check prior releases even if GitHub artifacts have expired. After any unclear submission, do not authorize another upload based on a missing or delayed record.
