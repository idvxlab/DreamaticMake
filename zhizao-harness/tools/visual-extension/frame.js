'use strict';

// Offscreen document. Only the extension worker supplies a tab stream ID and
// a positive list of public rectangles. No frame is recorded or sent whole.
(() => {
  const runtime = chrome.runtime;
  const timeout = {start: 10000, snap: 6000, idle: 180000};
  let session;

  function stop(owner) {
    if (!owner || owner !== session) return;
    session = undefined;
    clearTimeout(owner.idle);
    clearTimeout(owner.deadline);
    owner.reader?.cancel().catch(() => {});
    owner.track?.stop();
    owner.abort?.();
  }

  async function start(owner, streamId, width, height) {
    // Unconstrained tab streams may be letterboxed to the screen ratio.
    // Ask for the authorized viewport, rounded out to even video pixels.
    const media = await navigator.mediaDevices.getUserMedia({
      audio: false,
      video: {mandatory: {chromeMediaSource: 'tab', chromeMediaSourceId: streamId,
        maxWidth: width + width % 2, maxHeight: height + height % 2}}
    });
    const tracks = media.getTracks();
    // Permission resolution could have raced a stop, timeout or new session.
    if (session !== owner || tracks.length !== 1 || tracks[0].kind !== 'video') {
      for (const track of tracks) track.stop();
      throw Error();
    }
    const track = owner.track = tracks[0];
    if (track.readyState !== 'live') throw Error();
    track.addEventListener('ended', () => stop(owner), {once: true});
    // A static tab need not generate damage frames. Request a low refresh
    // floor from the granted video track, never a cached frame or a page edit.
    if (track.applyConstraints) {
      await track.applyConstraints({frameRate: {min: 2}});
      if (session !== owner || track.readyState !== 'live') throw Error();
    }
    const processor = new MediaStreamTrackProcessor({track, maxBufferSize: 1});
    owner.reader = processor.readable.getReader();
    return {ok: true};
  }

  function dimensions(w, h) {
    return Number.isInteger(w) && Number.isInteger(h) && w > 0 && h > 0 &&
      w <= 8192 && h <= 8192 && w * h <= 33554432;
  }

  function validMask({width, height, regions, inputBox}) {
    const inside = r => r && [r.x, r.y, r.width, r.height].every(Number.isFinite) &&
      r.x >= 0 && r.y >= 0 && r.width > 0 && r.height > 0 &&
      r.x + r.width <= width && r.y + r.height <= height;
    return dimensions(width, height) && Array.isArray(regions) && regions.length <= 64 &&
      (regions.length || !!inputBox) && (inputBox === undefined || inside(inputBox)) && regions.every(inside) &&
      regions.reduce((sum, r) => sum + r.width * r.height, 0) < width * height;
  }

  function outsideInput(box, input) {
    if (!input) return [box];
    const {x, y, width, height} = box;
    const left = Math.max(x, input.x), top = Math.max(y, input.y);
    const right = Math.min(x + width, input.x + input.width);
    const bottom = Math.min(y + height, input.y + input.height);
    if (left >= right || top >= bottom) return [box];
    // No input pixels go through drawImage, even transiently or on a scaling retry.
    return [
      {x, y, width, height: top - y},
      {x, y: bottom, width, height: y + height - bottom},
      {x, y: top, width: left - x, height: bottom - top},
      {x: right, y: top, width: x + width - right, height: bottom - top}
    ].filter(part => part.width > 0 && part.height > 0);
  }

  function draw(frame, mask) {
    const {width, height, regions, inputBox} = mask;
    const vw = frame.displayWidth, vh = frame.displayHeight;
    // A tab resize or letterboxing invalidates the mapping, even if each
    // given rectangle happens to fit in both images. Allow pixel rounding.
    if (!dimensions(vw, vh) || Math.abs(vw * height - vh * width) > width + height) throw Error();
    const boxes = regions.flatMap(box => outsideInput(box, inputBox));
    const canvas = document.createElement('canvas');
    const ctx = canvas.getContext('2d', {alpha: false});
    try {
      for (let scale = Math.min(1, 1600 / width, 900 / height); scale > 0.01; scale *= 0.75) {
        const w = canvas.width = Math.floor(width * scale);
        const h = canvas.height = Math.floor(height * scale);
        if (!w || !h) break;
        ctx.fillStyle = '#fff';
        ctx.fillRect(0, 0, w, h);
        ctx.imageSmoothingEnabled = false;
        let painted = false;
        for (const box of boxes) {
          // Round public content inwards at BOTH resolutions. Leave a small
          // guard for video chroma subsampling. No unmasked staging bitmap.
          const sx = Math.ceil(box.x * vw / width) + 2;
          const sy = Math.ceil(box.y * vh / height) + 2;
          const ex = Math.floor((box.x + box.width) * vw / width) - 2;
          const ey = Math.floor((box.y + box.height) * vh / height) - 2;
          const x = Math.ceil(sx * w / vw), y = Math.ceil(sy * h / vh);
          const dx = Math.floor(ex * w / vw) - x, dy = Math.floor(ey * h / vh) - y;
          if (dx <= 0 || dy <= 0) continue;
          ctx.drawImage(frame, sx, sy, ex - sx, ey - sy, x, y, dx, dy);
          painted = true;
        }
        if (inputBox) {
          // Even if another region overlaps it, preserve only the geometry
          // of the search input. Never expose a saved query or suggestion.
          const x = Math.floor(inputBox.x * w / width), y = Math.floor(inputBox.y * h / height);
          const dx = Math.ceil((inputBox.x + inputBox.width) * w / width) - x;
          const dy = Math.ceil((inputBox.y + inputBox.height) * h / height) - y;
          if (dx <= 4 || dy <= 4) throw Error();
          ctx.fillStyle = '#fff';
          ctx.fillRect(x - 2, y - 2, dx + 4, dy + 4);
          ctx.strokeStyle = '#2563eb';
          ctx.lineWidth = 2;
          ctx.strokeRect(x + 1, y + 1, dx - 2, dy - 2);
          painted = true;
        }
        if (!painted) throw Error();
        const url = canvas.toDataURL('image/png');
        if (!url.startsWith('data:image/png;base64,')) throw Error();
        const png = url.slice('data:image/png;base64,'.length);
        // Python checks both raw and RGB-reencoded PNG sizes against 1 MiB.
        // Leave headroom for re-encoding and the review envelope.
        if (png.length && png.length <= 1200000) return {ok: true, width: w, height: h, png};
      }
      throw Error();
    } finally {
      canvas.width = canvas.height = 0;
    }
  }

  async function snap(owner, mask) {
    // Do not use a cached frame from a prior page or a previous login. Drop
    // the sole possible queued frame and require a newer one after the call.
    let first;
    for (;;) {
      const {value: frame, done} = await owner.reader.read();
      if (done || !frame) throw Error();
      try {
        if (owner !== session || owner.track.readyState !== 'live' || owner.track.muted ||
            !Number.isFinite(frame.timestamp)) throw Error();
        if (first === undefined) first = frame.timestamp;
        else if (frame.timestamp > first) return draw(frame, mask);
      } finally {
        frame.close();
      }
    }
  }

  async function handle(request) {
    const {op} = request;
    if (op === 'stop') {
      stop(session);
      return {ok: true};
    }
    if (op === 'start') {
      if (session || !dimensions(request.width, request.height) ||
          typeof request.streamId !== 'string' || !request.streamId.trim() ||
          request.streamId.length > 4096) return {ok: false};
      session = {};
    } else if (op !== 'snap' || !session?.reader || session.busy || !validMask(request)) {
      return {ok: false};
    }
    const owner = session;
    owner.busy = true;
    clearTimeout(owner.idle);
    try {
      const aborted = new Promise((_, reject) => {owner.abort = reject;});
      owner.deadline = setTimeout(() => stop(owner), timeout[op]);
      const work = op === 'start' ? start(owner, request.streamId, request.width, request.height) : snap(owner, request);
      const result = await Promise.race([work, aborted]);
      if (owner !== session) return {ok: false};
      owner.idle = setTimeout(() => stop(owner), timeout.idle);
      return result;
    } catch {
      stop(owner);
      return {ok: false};
    } finally {
      clearTimeout(owner.deadline);
      owner.abort = undefined;
      owner.busy = false;
    }
  }

  runtime.onMessage.addListener((request, sender, respond) => {
    if (request?.target !== 'frame' || sender?.id !== runtime.id || sender.tab ||
        (sender.url !== undefined && sender.url !== runtime.getURL('worker.js'))) return;
    handle(request).then(respond, () => respond({ok: false}));
    return true;
  });
  addEventListener('pagehide', () => stop(session));
})();
