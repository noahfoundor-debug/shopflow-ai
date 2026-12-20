function escapeXml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

export function syntheticCoverDataUrl(match) {
  const title = escapeXml(match?.title || match?.originalId || "门店模板");
  const version = escapeXml(match?.templateVersion || "v1");
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="640" height="360" viewBox="0 0 640 360">
  <defs>
    <linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0" stop-color="#3b1410"/>
      <stop offset="1" stop-color="#7c2d12"/>
    </linearGradient>
  </defs>
  <rect width="640" height="360" rx="16" fill="url(#bg)"/>
  <circle cx="320" cy="196" r="86" fill="#1f0a08" stroke="#f59e0b" stroke-width="6"/>
  <path d="M250 196 Q320 156 390 196 Q320 236 250 196Z" fill="#dc2626"/>
  <circle cx="296" cy="188" r="9" fill="#fde68a"/><circle cx="338" cy="202" r="7" fill="#86efac"/>
  <path d="M292 92 q-14 -22 0 -42 M320 88 q-14 -22 0 -42 M348 92 q-14 -22 0 -42" fill="none" stroke="#fdba74" stroke-width="6" stroke-linecap="round"/>
  <rect x="16" y="16" width="212" height="30" rx="15" fill="#000000" fill-opacity="0.55"/>
  <text x="122" y="37" text-anchor="middle" font-family="sans-serif" font-size="15" fill="#fef3c7">测试占位 · 模板封面</text>
  <text x="320" y="314" text-anchor="middle" font-family="sans-serif" font-size="22" font-weight="700" fill="#fff7ed">${title}</text>
  <text x="320" y="340" text-anchor="middle" font-family="monospace" font-size="14" fill="#fed7aa">${version} · 契约未提供封面图</text>
</svg>`;
  return `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`;
}

export function mountSyntheticVideoPlaceholder(container) {
  container.replaceChildren();
  container.className = "video-placeholder is-synthetic";
  const badge = document.createElement("div");
  badge.className = "placeholder-badge";
  badge.textContent = "测试占位（本地合成占位素材）";
  const canvas = document.createElement("canvas");
  canvas.width = 640;
  canvas.height = 360;
  canvas.className = "placeholder-canvas";
  const note = document.createElement("p");
  note.className = "placeholder-note";
  note.textContent = "仅用于本地界面联调，非模板真实原片；不会据此伪造服务端完整播放凭证。";
  container.append(badge, canvas, note);

  const ctx = canvas.getContext("2d");
  let frame = 0;
  let raf = 0;
  const render = () => {
    frame += 1;
    const t = frame / 30;
    const gradient = ctx.createLinearGradient(0, 0, 640, 360);
    gradient.addColorStop(0, "#1c1917");
    gradient.addColorStop(1, "#7c2d12");
    ctx.fillStyle = gradient;
    ctx.fillRect(0, 0, 640, 360);
    ctx.fillStyle = "#f59e0b";
    ctx.beginPath();
    ctx.arc(320 + Math.sin(t) * 60, 180, 48, 0, Math.PI * 2);
    ctx.fill();
    ctx.fillStyle = "#fff7ed";
    ctx.font = "bold 24px sans-serif";
    ctx.textAlign = "center";
    ctx.fillText("本地合成占位画面（非真实广告原片）", 320, 290);
    ctx.font = "16px monospace";
    ctx.fillText(`t=${t.toFixed(1)}s`, 320, 322);
    raf = requestAnimationFrame(render);
  };
  render();
  return () => cancelAnimationFrame(raf);
}
