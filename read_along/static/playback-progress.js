const audio = document.getElementById("playable-audio");
let lastPosition = Number(audio.dataset.position);
let restored = false;

function restorePosition() {
    if (lastPosition > 0) {
        audio.currentTime = Math.min(lastPosition, audio.duration);
    }
    restored = true;
}

if (audio.readyState >= HTMLMediaElement.HAVE_METADATA) {
    restorePosition();
} else {
    audio.addEventListener("loadedmetadata", restorePosition, { once: true });
}

function savePosition() {
    const position = audio.currentTime;
    if (!restored || audio.seeking || position === lastPosition) return;
    lastPosition = position;

    // Keep the write alive when the owner navigates away or closes the page.
    fetch(audio.dataset.progressUrl, {
        method: "POST",
        body: new URLSearchParams({ csrf_token: audio.dataset.csrfToken, position }),
        keepalive: true,
    }).then(response => {
        if (!response.ok) throw new Error("Progress was not saved");
    }).catch(() => {
        if (lastPosition === position) lastPosition = NaN;
    });
}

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
