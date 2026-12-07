const audio = document.getElementById("playable-audio");
let lastPosition = Number(audio.dataset.position);
let restored = false;
let restoringTo;
const player = Array.from(crypto.getRandomValues(new Uint32Array(4)), n => n.toString(16).padStart(8, "0")).join("");
let action = 0;
let sequence = 0;
let claimPending = false;

function restorePosition() {
    if (lastPosition > 0) {
        restoringTo = Math.min(lastPosition, audio.duration);
        audio.currentTime = restoringTo;
    }
    restored = true;
}

if (audio.readyState >= HTMLMediaElement.HAVE_METADATA) {
    restorePosition();
} else {
    audio.addEventListener("loadedmetadata", restorePosition, { once: true });
}

function sendPosition(claim) {
    const position = audio.currentTime;
    if (!restored || (!claim && (!action || claimPending || audio.seeking || position === lastPosition))) return;
    lastPosition = position;
    const observation = ++sequence;
    if (claim) {
        action = observation;
        claimPending = true;
    }
    const generation = action;

    // Keep the write alive when the owner navigates away or closes the page.
    fetch(audio.dataset.progressUrl, {
        method: "POST",
        body: new URLSearchParams({
            csrf_token: audio.dataset.csrfToken, position, player,
            action: generation, sequence: observation,
        }),
        keepalive: true,
    }).then(response => {
        if (!response.ok) throw new Error("Progress was not saved");
        if (claim && generation === action) {
            claimPending = false;
            if (audio.paused || document.hidden) savePosition();
        }
    }).catch(() => {
        if (observation !== sequence) return;
        lastPosition = NaN;
        if (claim) {
            claimPending = false;
            action = 0;
        }
    });
}

function savePosition() {
    sendPosition(false);
}

function claimPosition() {
    sendPosition(true);
}

audio.addEventListener("play", claimPosition);
audio.addEventListener("deliberate-seek", claimPosition);
audio.addEventListener("seeking", () => {
    if (audio.currentTime !== restoringTo) claimPosition();
});
audio.addEventListener("seeked", () => { restoringTo = undefined; });
audio.addEventListener("timeupdate", () => {
    if (!audio.paused && !(Math.abs(audio.currentTime - lastPosition) < 5)) savePosition();
});
for (const event of ["pause", "seeked", "ended"]) {
    audio.addEventListener(event, savePosition);
}
document.addEventListener("visibilitychange", () => {
    if (document.hidden) savePosition();
});
window.addEventListener("pagehide", savePosition);
