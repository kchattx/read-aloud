(() => {
  const audio = document.getElementById('playable-audio');
  const canvas = document.getElementById('audio-waveform');
  const drawing = canvas.getContext('2d');
  const OfflineContext = window.OfflineAudioContext || window.webkitOfflineAudioContext;
  if (!drawing || !OfflineContext) return;

  async function showWaveform() {
    const response = await fetch(audio.src);
    if (!response.ok) return;
    // A low sample rate keeps the decoded buffer smaller for long recordings.
    const decoder = new OfflineContext(1, 1, 8000);
    const decoded = await decoder.decodeAudioData(await response.arrayBuffer());
    const peaks = new Float32Array(120);
    for (let channel = 0; channel < decoded.numberOfChannels; channel++) {
      const samples = decoded.getChannelData(channel);
      for (let bar = 0; bar < peaks.length; bar++) {
        const start = Math.floor(bar * samples.length / peaks.length);
        const end = Math.floor((bar + 1) * samples.length / peaks.length);
        for (let sample = start; sample < end; sample++) {
          peaks[bar] = Math.max(peaks[bar], Math.abs(samples[sample]));
        }
      }
    }
    const maximum = Math.max(...peaks) || 1;
    const barWidth = canvas.width / peaks.length;
    function draw() {
      const duration = Number.isFinite(audio.duration) ? audio.duration : decodedDuration;
      const played = audio.currentTime / duration;
      drawing.clearRect(0, 0, canvas.width, canvas.height);
      peaks.forEach((peak, bar) => {
        const height = Math.max(2, peak / maximum * canvas.height);
        drawing.fillStyle = bar / peaks.length < played ? 'CanvasText' : 'GrayText';
        drawing.fillRect(bar * barWidth, (canvas.height - height) / 2, barWidth * 0.7, height);
      });
    }
    const decodedDuration = decoded.duration;
    audio.addEventListener('timeupdate', draw);
    audio.addEventListener('loadedmetadata', draw);
    window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change', draw);
    draw();
    canvas.hidden = false;
  }

  // Decoding support can vary independently of native audio playback.
  showWaveform().catch(() => {});
})();
