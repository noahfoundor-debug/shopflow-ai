export const FRAME_GAP_TOLERANCE_MS = 250;
export const EDGE_TOLERANCE_MS = 250;

function toFiniteMs(value) {
  const num = Number(value);
  return Number.isFinite(num) ? Math.round(num) : NaN;
}

export function mergePlayedRanges(ranges) {
  const normalized = (Array.isArray(ranges) ? ranges : [])
    .map((pair) => {
      if (!Array.isArray(pair) || pair.length < 2) return null;
      const start = Math.max(0, toFiniteMs(pair[0]));
      const end = Math.max(0, toFiniteMs(pair[1]));
      if (!Number.isFinite(start) || !Number.isFinite(end) || end <= start) return null;
      return [start, end];
    })
    .filter(Boolean)
    .sort((a, b) => a[0] - b[0] || a[1] - b[1]);

  const merged = [];
  for (const [start, end] of normalized) {
    const last = merged[merged.length - 1];
    if (last && start <= last[1]) {
      last[1] = Math.max(last[1], end);
    } else {
      merged.push([start, end]);
    }
  }
  return merged;
}

export function timeRangesToMs(timeRanges, durationMs = 0) {
  if (!timeRanges || typeof timeRanges.length !== "number") return [];
  const limit = Number.isFinite(durationMs) && durationMs > 0 ? Math.round(durationMs) : 0;
  const ranges = [];
  for (let i = 0; i < timeRanges.length; i += 1) {
    const start = toFiniteMs(timeRanges.start(i) * 1000);
    const end = toFiniteMs(timeRanges.end(i) * 1000);
    if (!Number.isFinite(start) || !Number.isFinite(end)) continue;
    const clampedStart = limit ? Math.min(start, limit) : start;
    const clampedEnd = limit ? Math.min(end, limit) : end;
    if (clampedEnd > clampedStart) ranges.push([clampedStart, clampedEnd]);
  }
  return mergePlayedRanges(ranges);
}

export function evaluatePlayedCoverage(playedRanges, durationMs, options = {}) {
  const tolerance = Math.min(EDGE_TOLERANCE_MS, Math.max(150, Math.round(durationMs * 0.02)));
  const edgeToleranceMs = options.edgeToleranceMs ?? tolerance;
  const maxGapMs = options.maxGapMs ?? tolerance;
  const duration = toFiniteMs(durationMs);
  const merged = mergePlayedRanges(playedRanges);

  if (!Number.isFinite(duration) || duration <= 0) {
    return {
      covered: false,
      ratio: 0,
      coveredMs: 0,
      durationMs: 0,
      mergedRanges: merged,
      gaps: [],
      reason: "缺少有效视频时长（duration_ms）",
    };
  }
  if (merged.length === 0) {
    return {
      covered: false,
      ratio: 0,
      coveredMs: 0,
      durationMs: duration,
      mergedRanges: merged,
      gaps: [[0, duration]],
      reason: "尚未播放原片",
    };
  }

  let coveredMs = 0;
  const gaps = [];
  for (let i = 0; i < merged.length; i += 1) {
    const start = Math.max(0, Math.min(duration, merged[i][0]));
    const end = Math.max(0, Math.min(duration, merged[i][1]));
    if (end > start) coveredMs += end - start;
    if (i === 0 && merged[i][0] > edgeToleranceMs) {
      gaps.push([0, merged[i][0]]);
    }
    if (i > 0) {
      const gapStart = merged[i - 1][1];
      const gapEnd = merged[i][0];
      if (gapEnd - gapStart > maxGapMs) {
        gaps.push([gapStart, gapEnd]);
      }
    }
    if (i === merged.length - 1 && merged[i][1] < duration - edgeToleranceMs) {
      gaps.push([merged[i][1], duration]);
    }
  }

  const ratio = Math.min(1, coveredMs / duration);
  const startsAtHead = merged[0][0] <= edgeToleranceMs;
  const endsAtTail = merged[merged.length - 1][1] >= duration - edgeToleranceMs;
  const withinDuration = merged[merged.length - 1][1] <= duration + tolerance;
  const covered = withinDuration && startsAtHead && endsAtTail && gaps.length === 0 && coveredMs >= duration - tolerance;

  let reason = "";
  if (!withinDuration) {
    reason = "播放区间超过原片时长";
  } else if (!startsAtHead) {
    reason = `片头 0–${merged[0][0]}ms 未播放`;
  } else if (gaps.length > 0) {
    const [gapStart, gapEnd] = gaps[0];
    reason = `存在跳播空洞 ${gapStart}–${gapEnd}ms（${((gapEnd - gapStart) / 1000).toFixed(2)}s），需补播完整区间`;
  } else if (!endsAtTail) {
    reason = `片尾 ${merged[merged.length - 1][1]}–${duration}ms 未播放`;
  }

  if (!covered && !reason) reason = "累计未播时长超过容差，请完整重播";
  return { covered, ratio, coveredMs, durationMs: duration, mergedRanges: merged, gaps, reason };
}

export function videoIdentity(match) {
  if (!match) return "";
  return [
    match.templateId || match.originalId || "",
    match.templateVersion || "",
    match.originalVersion ?? "",
    match.sourceHash || "",
  ].join(":");
}

export function checkVideoPlayable(match) {
  if (!match) return { ok: false, reason: "未选择模板" };
  if (match.hasVideo !== true) {
    return { ok: false, reason: match.videoInvalidReason || "暂无视频（has_video=false）" };
  }
  if (typeof match.originalId !== "string" || !match.originalId.trim()) {
    return { ok: false, reason: "视频元数据缺少有效 originalId，禁止确认" };
  }
  if (typeof match.sourceHash !== "string" || !match.sourceHash.trim()) {
    return { ok: false, reason: "视频元数据缺少有效 sourceHash，禁止确认" };
  }
  const declared = match.declaredDurationMs ?? match.durationMs;
  if (!Number.isInteger(declared) || declared <= 0) {
    return { ok: false, reason: "视频元数据缺少有效 duration_ms，禁止确认" };
  }
  if (typeof match.videoUrl !== "string" || !match.videoUrl.trim()) {
    return { ok: false, reason: "缺少有效视频地址，禁止确认" };
  }
  return { ok: true, reason: "" };
}

export function serializePlayedRangesHeader(mergedRanges) {
  return JSON.stringify(mergePlayedRanges(mergedRanges));
}

export function isPlaybackExpired(playback, now = Date.now()) {
  return Boolean(playback?.expiresMs && playback.expiresMs <= now);
}
