const cache = new Map();

export function peaks(channels, buckets) {
  const data = new Float32Array(buckets * 2);
  const length = channels[0]?.length || 0;
  for (let i = 0; i < buckets; i++) {
    const start = Math.floor(i * length / buckets);
    const end = Math.floor((i + 1) * length / buckets);
    let low = Infinity;
    let high = -Infinity;
    for (const channel of channels) {
      for (let j = start; j < end; j++) {
        low = Math.min(low, channel[j]);
        high = Math.max(high, channel[j]);
      }
    }
    data[2 * i] = start < end ? low : (data[2 * i - 2] ?? 0);
    data[2 * i + 1] = start < end ? high : (data[2 * i - 1] ?? 0);
  }
  return data;
}

export async function loadPeaks(url, signal, buckets = 2048) {
  const cached = cache.get(url);
  if (cached?.length === buckets * 2) return cached;
  if (typeof OfflineAudioContext === 'undefined') throw new Error('Web Audio is unavailable');
  const response = await fetch(url, {signal});
  if (!response.ok) throw new Error(response.statusText);
  const buffer = await response.arrayBuffer();
  const decoded = await new OfflineAudioContext(1, 1, 8000).decodeAudioData(buffer);
  signal.throwIfAborted();
  const channels = Array.from({length:decoded.numberOfChannels}, (_, i) => decoded.getChannelData(i));
  const data = peaks(channels, buckets);
  cache.delete(url);
  cache.set(url, data);
  if (cache.size > 16) cache.delete(cache.keys().next().value);
  return data;
}

export function draw(canvas, data, progress) {
  const {width, height} = canvas;
  const ctx = canvas.getContext('2d');
  const style = getComputedStyle(canvas);
  const mid = height / 2;
  ctx.clearRect(0, 0, width, height);
  if (!data) {
    ctx.fillStyle = style.getPropertyValue('--line');
    ctx.fillRect(0, Math.floor(mid), width, 1);
    return;
  }
  let peak = 0.1;
  for (const sample of data) peak = Math.max(peak, Math.abs(sample));
  const scale = mid * 0.9 / peak;
  const boundary = Math.ceil(width * progress);
  ctx.fillStyle = style.getPropertyValue('--text');
  const buckets = data.length / 2;
  for (let x = 0; x < width; x++) {
    if (x === boundary) ctx.fillStyle = style.getPropertyValue('--muted');
    const first = Math.floor(x * buckets / width);
    const end = Math.floor((x + 1) * buckets / width);
    let low = data[first * 2];
    let high = data[first * 2 + 1];
    for (let i = first + 1; i < end; i++) {
      low = Math.min(low, data[i * 2]);
      high = Math.max(high, data[i * 2 + 1]);
    }
    ctx.fillRect(x, mid - high * scale, 1, Math.max(1, (high - low) * scale));
  }
}
