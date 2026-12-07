# Read Along

A private library for reading saved text and listening to its narration.

## Language

**Reading**:
A saved library item containing immutable text and, for uploads, the original document.

**Trash**:
Where a removed **Reading** stays recoverable for 30 days after it was moved there.

**Playable audio**:
Generated narration of a **Reading** that the owner can listen to, whether or not its wording and timings have been checked.

**Verified read-along**:
A **Reading** whose **Playable audio** has passed wording and timing checks for word highlighting and sentence tap-to-seek.

**Resume position**:
The saved point in a **Reading**’s **Playable audio** where the owner can pick up listening. It follows the player whose play or seek action the server most recently accepted, across tabs and devices.
