function remove(chosen, matches) {
  for (let i = chosen.length - 1; i >= 0; i--) {
    if (matches(chosen[i])) chosen.splice(i, 1);
  }
}

export function pinsOf(chosen, code) {
  return chosen.filter(r => r.code === code && r.position_s != null).sort((a, b) => a.position_s - b.position_s);
}

export function toggleMark(chosen, code) {
  if (chosen.some(r => r.code === code)) remove(chosen, r => r.code === code);
  else chosen.push({code, segment_idx:null, position_s:null});
  return chosen;
}

export function pinMark(chosen, code, time) {
  const position = Math.round(Math.max(0, time) * 10) / 10;
  remove(chosen, r => r.code === code && r.position_s == null);
  if (!pinsOf(chosen, code).some(r => Math.abs(r.position_s - position) < 0.05)) {
    chosen.push({code, segment_idx:null, position_s:position});
  }
  return chosen;
}

export function unpin(chosen, code, position) {
  remove(chosen, r => r.code === code && r.position_s === position);
  if (!chosen.some(r => r.code === code)) toggleMark(chosen, code);
  return chosen;
}
