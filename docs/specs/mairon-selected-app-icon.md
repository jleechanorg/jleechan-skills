# Selected Mairon application icon

## Outcome
Use the selected teal-and-gold ring artwork for the Mairon iOS app icon and as the Mac icon build source.

## Non-goals
No changes to app behavior, signing, distribution, or the Mac icon build process.

## Acceptance
Both asset catalog paths contain the same selected 1024×1024 RGB PNG without transparency. The native iOS asset build accepts it, and the Mac build produces an AppIcon.icns from it.

## User story
As a Mairon user, I can recognize the same app icon across iOS and Mac.

## Proof plan
Decode and compare the two PNGs, confirm truecolor without alpha, and verify both catalog references. On an authorized Mac, build the iOS asset catalog and the desktop bundle and check the rendered icons against the selected artwork.

## Mock
The supplied artwork is the approved design reference. No additional mock is needed.

## Risk
The Mac source is also a portrait asset; any existing consumer of that catalog asset will display the new artwork. No code paths change.
