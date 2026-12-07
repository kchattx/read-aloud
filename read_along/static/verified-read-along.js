(() => {
  const audio = document.querySelector('audio');
  const article = document.querySelector('article');
  const status = document.querySelector('#verification');
  const followButton = document.querySelector('#follow-sentence');

  function enableTrack(track) {
    const fragment = document.createDocumentFragment();
    const words = [];
    let following = true;
    for (const parts of track) {
      const sentence = document.createElement('span');
      sentence.className = 'seek-sentence';
      sentence.setAttribute('role', 'button');
      sentence.tabIndex = 0;
      const start = parts.find(part => typeof part !== 'string').start;
      const seek = () => {
        audio.currentTime = start;
        audio.dispatchEvent(new Event('deliberate-seek'));
        following = true;
        followButton.hidden = true;
        sentence.scrollIntoView({ block: 'nearest' });
        if (audio.paused) audio.play().catch(() => {
          // Native controls remain available if playback cannot start.
        });
      };
      sentence.addEventListener('click', seek);
      sentence.addEventListener('keydown', event => {
        if (event.key === 'Enter' || event.key === ' ') {
          event.preventDefault();
          seek();
        }
      });
      for (const part of parts) {
        if (typeof part === 'string') {
          sentence.append(part);
        } else {
          const node = document.createElement('span');
          node.textContent = part.text;
          sentence.append(node);
          words.push({ ...part, node, sentence });
        }
      }
      fragment.append(sentence);
    }
    article.replaceChildren(fragment);

    let currentWord;
    let currentSentence;
    const suspend = () => {
      following = false;
      followButton.hidden = false;
    };
    window.addEventListener('wheel', suspend, { passive: true });
    window.addEventListener('touchmove', suspend, { passive: true });
    window.addEventListener('keydown', event => {
      if (!event.defaultPrevented && !event.target.closest('audio, button, a') &&
          ['PageUp', 'PageDown', 'Home', 'End', 'ArrowUp', 'ArrowDown', ' '].includes(event.key)) {
        suspend();
      }
    });
    followButton.addEventListener('click', () => {
      following = true;
      followButton.hidden = true;
      currentSentence?.scrollIntoView({ block: 'center' });
    });

    function update() {
      const time = audio.currentTime;
      // Find the latest onset without scanning the whole Reading every frame.
      let low = 0;
      let high = words.length;
      while (low < high) {
        const middle = Math.floor((low + high) / 2);
        if (words[middle].start <= time) low = middle + 1;
        else high = middle;
      }
      const latest = words[low - 1];
      const word = time < latest?.end ? latest.node : undefined;
      if (currentWord !== word) {
        currentWord?.removeAttribute('aria-current');
        word?.setAttribute('aria-current', 'true');
        currentWord = word;
      }
      const sentence = latest?.sentence ?? words[0].sentence;
      if (currentSentence !== sentence) {
        currentSentence = sentence;
        if (following && !audio.paused) sentence.scrollIntoView({ block: 'nearest' });
      }
    }

    let frame;
    function tick() {
      update();
      if (!audio.paused && !audio.ended) frame = requestAnimationFrame(tick);
    }
    function startFollowingPlayback() {
      cancelAnimationFrame(frame);
      currentSentence = undefined;
      tick();
    }
    audio.addEventListener('play', startFollowingPlayback);
    for (const event of ['timeupdate', 'seeking', 'seeked', 'loadedmetadata', 'pause', 'ended']) {
      audio.addEventListener(event, update);
    }
    startFollowingPlayback();
  }

  async function check() {
    try {
      const response = await fetch(status.dataset.url, { redirect: 'error' });
      if (!response.ok) return;
      const result = await response.json();
      if (result.status === 'verified') {
        enableTrack(result.track);
        status.textContent = 'Verified read-along is available.';
      } else if (result.status === 'discrepancy') {
        status.textContent = 'Possible wording discrepancy. The transcript may differ from the Reading; audio is still playable.';
      } else if (result.status === 'unusable') {
        status.textContent = 'Word timings are unusable. Audio is still playable.';
      } else if (result.status === 'incomplete' && result.checking) {
        setTimeout(check, 750);
      }
    } catch {
      // A failed timing request leaves the original text and basic playback intact.
    }
  }

  check();
})();
