(() => {
  const audio = document.querySelector('audio');
  const article = document.querySelector('article');
  const status = document.querySelector('#verification');
  const followButton = document.querySelector('#follow-sentence');

  function decorateMarkdown(track, makeSentence) {
    const text = track.flat().map(part => typeof part === 'string' ? part : part.text).join('');
    // Older tracks included the renderer's final block terminator.
    if (text === article.textContent + '\n') article.append('\n');
    if (article.textContent !== text) throw new Error('Timings do not match the rendered Reading');
    const walker = document.createTreeWalker(article, NodeFilter.SHOW_TEXT);
    const nodes = [];
    while (walker.nextNode()) nodes.push(walker.currentNode);
    let index = 0;
    let offset = 0;
    const words = [];
    for (const parts of track) {
      const sentence = makeSentence(parts);
      const label = parts.map(part => typeof part === 'string' ? part : part.text).join('').trim();
      let fragment;
      let container;
      for (const part of parts) {
        const word = typeof part !== 'string';
        let remaining = word ? part.text.length : part.length;
        const highlights = [];
        while (remaining) {
          const node = nodes[index];
          const length = Math.min(remaining, node.length - offset);
          const value = node.data.slice(offset, offset + length);
          // Keep existing markup and link navigation intact. A sentence can
          // span several text nodes (and a word can span inline formatting).
          if (!fragment) fragment = document.createDocumentFragment();
          if (!container && (word || value.trim())) {
            container = document.createElement('span');
            fragment.append(container);
            if (!node.parentElement.closest('a')) {
              container.className = 'seek-sentence';
              container.addEventListener('click', sentence.seek);
              if (!sentence.node) {
                sentence.node = container;
                container.setAttribute('role', 'button');
                container.setAttribute('aria-label', label);
                container.tabIndex = 0;
                container.addEventListener('keydown', sentence.keydown);
              }
            }
            sentence.anchor ??= container;
          }
          if (word) {
            const highlight = document.createElement('span');
            highlight.textContent = value;
            container.append(highlight);
            highlights.push(highlight);
          } else {
            (container ?? fragment).append(value);
          }
          remaining -= length;
          offset += length;
          if (offset === node.length) {
            node.replaceWith(fragment);
            index++;
            offset = 0;
            fragment = container = undefined;
          }
        }
        if (word) words.push({ ...part, nodes: highlights, sentence });
      }
      // A sentence may end midway through a text node.
      if (fragment) {
        const node = nodes[index];
        node.before(fragment);
        node.deleteData(0, offset);
        offset = 0;
      }
      // A sentence entirely inside a link still needs a seek control.
      if (!sentence.node) {
        const button = document.createElement('button');
        button.type = 'button';
        button.textContent = 'Seek';
        button.setAttribute('aria-label', label);
        button.addEventListener('click', sentence.seek);
        sentence.anchor.closest('a').before(button);
        sentence.node = button;
      }
    }
    return words;
  }

  function enableTrack(track) {
    let following = true;
    function makeSentence(parts) {
      const sentence = {};
      const start = parts.find(part => typeof part !== 'string').start;
      sentence.seek = () => {
        audio.currentTime = start;
        audio.dispatchEvent(new Event('deliberate-seek'));
        following = true;
        followButton.hidden = true;
        sentence.node.scrollIntoView({ block: 'nearest' });
        if (audio.paused) audio.play().catch(() => {
          // Native controls remain available if playback cannot start.
        });
      };
      sentence.keydown = event => {
        if (event.key === 'Enter' || event.key === ' ') {
          event.preventDefault();
          sentence.seek();
        }
      };
      return sentence;
    }
    let words;
    if (article.classList.contains('markdown')) {
      words = decorateMarkdown(track, makeSentence);
    } else {
      const fragment = document.createDocumentFragment();
      words = [];
      for (const parts of track) {
        const sentence = makeSentence(parts);
        const span = sentence.node = document.createElement('span');
        span.className = 'seek-sentence';
        span.setAttribute('role', 'button');
        span.tabIndex = 0;
        span.addEventListener('click', sentence.seek);
        span.addEventListener('keydown', sentence.keydown);
        for (const part of parts) {
          if (typeof part === 'string') {
            span.append(part);
          } else {
            const node = document.createElement('span');
            node.textContent = part.text;
            span.append(node);
            words.push({ ...part, nodes: [node], sentence });
          }
        }
        fragment.append(span);
      }
      article.replaceChildren(fragment);
    }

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
      currentSentence?.node.scrollIntoView({ block: 'center' });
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
      const word = time < latest?.end ? latest : undefined;
      if (currentWord !== word) {
        currentWord?.nodes.forEach(node => node.removeAttribute('aria-current'));
        word?.nodes.forEach(node => node.setAttribute('aria-current', 'true'));
        currentWord = word;
      }
      const sentence = latest?.sentence ?? words[0].sentence;
      if (currentSentence !== sentence) {
        currentSentence = sentence;
        if (following && !audio.paused) sentence.node.scrollIntoView({ block: 'nearest' });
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
