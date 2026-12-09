/* AI ARMY 3D — Live military operations room.
 *
 * The room is a command floor: soldiers sit at lit desks while they work, stand
 * at their station when they are idle, step forward to the commander's mark to
 * speak (their words appear on a screen in front of them), and the wall screen
 * carries the channel's live numbers.
 */
(function () {
  'use strict';

  // ------------------------------------------------------------ state ----
  let scene, camera, renderer, clock, initialized = false;
  let labelsContainer = null;
  let roomGroup = null, desksGroup = null, propsGroup = null;
  let bigScreen = null;            // { mesh, canvas, ctx, texture }
  let portraitScreen = null;       // commander photo plane
  let soldierRigs = new Map();     // agentId -> rig
  let monitorScreens = [];         // { material, phase, base }
  let beacons = [];                // rotating hazard lights
  let radarDish = null;
  let speakCone = null;
  let accent = 0x22c55e;           // hall accent colour
  let screenVoice = null;       // { name, rank, at } while a soldier is on the air
  let channelStats = null;
  let camAngle = 0.1, camRadius = 18.4, camHeight = 6.9;
  const camTarget = new THREE.Vector3(0, 2.9, -2.4);
  let isDragging = false, prevX = 0, prevY = 0, dragging = false;
  let lastCaption = { text: '', at: 0 };
  let pairs = [];                  // [{ a, b, until }] handoff partnerships
  let pairGroup = null;
  let pairChips = null;
  const PAIR_TTL_MS = 90000;

  // Layout constants (world units). The commander sits at +Z, the wall screen is at -Z.
  const DESK = { w: 3.0, d: 1.5, h: 0.78 };
  const ROW_Z = [-6.6, -3.6, -0.6, 2.4];
  const COL_X = [-6.6, -2.2, 2.2, 6.6];
  const SPEAK_MARK = new THREE.Vector3(0, 0, 2.9);
  const SCREEN_COLORS = [0x22d3ee, 0xe879f9, 0x4ade80, 0xfacc15, 0x38bdf8, 0xa78bfa, 0xfb7185];

  const RANK_STRIPES = {
    'field marshal': 5, general: 4, colonel: 3, major: 2, captain: 1, lieutenant: 1, sergeant: 0, soldier: 0
  };

  // ---------------------------------------------------------- helpers ----
  function mat(color, opts) {
    const o = Object.assign({ roughness: 0.62, metalness: 0.25 }, opts || {});
    return new THREE.MeshStandardMaterial(Object.assign({ color }, o));
  }

  function glowMat(color, intensity) {
    return new THREE.MeshStandardMaterial({
      color,
      emissive: color,
      emissiveIntensity: intensity === undefined ? 0.6 : intensity,
      roughness: 0.35,
      metalness: 0.15
    });
  }

  function box(w, h, d, material, x, y, z) {
    const m = new THREE.Mesh(new THREE.BoxGeometry(w, h, d), material);
    if (x !== undefined) m.position.set(x, y, z);
    return m;
  }

  function canvasPlane(width, height, draw, opts) {
    const canvas = document.createElement('canvas');
    const scale = (opts && opts.scale) || 2;
    canvas.width = Math.round(width * 96 * scale);
    canvas.height = Math.round(height * 96 * scale);
    const ctx = canvas.getContext('2d');
    if (draw) draw(ctx, canvas);
    const texture = new THREE.CanvasTexture(canvas);
    texture.anisotropy = 4;
    texture.colorSpace = THREE.SRGBColorSpace;
    const material = new THREE.MeshBasicMaterial({
      map: texture,
      transparent: !!(opts && opts.transparent),
      side: THREE.FrontSide
    });
    const mesh = new THREE.Mesh(new THREE.PlaneGeometry(width, height), material);
    return { mesh, canvas, ctx, texture, material, redraw: draw };
  }

  function stripeTexture(c1, c2) {
    const canvas = document.createElement('canvas');
    canvas.width = 128;
    canvas.height = 32;
    const ctx = canvas.getContext('2d');
    ctx.fillStyle = c1;
    ctx.fillRect(0, 0, 128, 32);
    ctx.fillStyle = c2;
    for (let i = -32; i < 160; i += 32) {
      ctx.beginPath();
      ctx.moveTo(i, 32);
      ctx.lineTo(i + 16, 0);
      ctx.lineTo(i + 32, 0);
      ctx.lineTo(i + 16, 32);
      ctx.closePath();
      ctx.fill();
    }
    const tex = new THREE.CanvasTexture(canvas);
    tex.wrapS = THREE.RepeatWrapping;
    tex.wrapT = THREE.RepeatWrapping;
    tex.repeat.set(4, 1);
    tex.colorSpace = THREE.SRGBColorSpace;
    return tex;
  }

  function hexToCss(hex) {
    return '#' + Number(hex).toString(16).padStart(6, '0');
  }

  function clamp(v, a, b) { return Math.max(a, Math.min(b, v)); }
  function lerp(a, b, t) { return a + (b - a) * t; }

  // ------------------------------------------------------- the room ----
  function buildFloorAndWalls() {
    const floorMat = mat(0x0b1219, { roughness: 0.92, metalness: 0.18 });
    const floor = new THREE.Mesh(new THREE.PlaneGeometry(30, 26), floorMat);
    floor.rotation.x = -Math.PI / 2;
    roomGroup.add(floor);

    // Tactical deck grid
    const grid = new THREE.GridHelper(30, 30, accent, 0x17242f);
    grid.position.y = 0.015;
    grid.material.opacity = 0.5;
    grid.material.transparent = true;
    roomGroup.add(grid);
    roomGroup.userData.grid = grid;

    // Painted lane markings leading to the commander's mark
    const laneMat = new THREE.MeshBasicMaterial({ color: 0xfacc15, transparent: true, opacity: 0.35 });
    [-1.05, 1.05].forEach(x => {
      const lane = new THREE.Mesh(new THREE.PlaneGeometry(0.09, 8.4), laneMat);
      lane.rotation.x = -Math.PI / 2;
      lane.position.set(x, 0.025, 5.4);
      roomGroup.add(lane);
    });
    const markRing = new THREE.Mesh(
      new THREE.RingGeometry(0.72, 0.86, 40),
      new THREE.MeshBasicMaterial({ color: 0xfacc15, transparent: true, opacity: 0.5, side: THREE.DoubleSide })
    );
    markRing.rotation.x = -Math.PI / 2;
    markRing.position.set(SPEAK_MARK.x, 0.03, SPEAK_MARK.z);
    roomGroup.add(markRing);
    speakCone = new THREE.Mesh(
      new THREE.ConeGeometry(1.35, 4.4, 24, 1, true),
      new THREE.MeshBasicMaterial({
        color: 0xf59e0b, transparent: true, opacity: 0.1, side: THREE.DoubleSide,
        blending: THREE.AdditiveBlending, depthWrite: false
      })
    );
    speakCone.position.set(SPEAK_MARK.x, 2.2, SPEAK_MARK.z);
    speakCone.visible = false;
    roomGroup.add(speakCone);

    // Hazard stripes along the room edges
    const hazard = new THREE.MeshStandardMaterial({ map: stripeTexture('#b8941c', '#111827'), roughness: 0.9 });
    const strip = (w, d, x, z) => roomGroup.add(box(w, 0.04, d, hazard, x, 0.03, z));
    strip(28, 0.5, 0, -10.4);
    strip(0.5, 24, -13.4, -1.5);
    strip(0.5, 24, 13.4, -1.5);

    // Walls
    const wallMat = mat(0x0d1723, { roughness: 0.8, metalness: 0.35 });
    const panelMat = mat(0x111f2e, { roughness: 0.7, metalness: 0.4 });
    roomGroup.add(box(30, 9.8, 0.5, wallMat, 0, 4.9, -11.6));
    [-14.9, 14.9].forEach(x => roomGroup.add(box(0.5, 9.8, 26, wallMat, x, 4.9, -1.5)));

    // Wall panel insets + lit trim strips
    const trimMat = glowMat(0x38bdf8, 0.28);
    [-11.6, -9.9, 11.6, 9.9].forEach(x => roomGroup.add(box(1.5, 2.2, 0.12, panelMat, x, 3.2, -11.3)));
    roomGroup.add(box(28, 0.07, 0.1, trimMat, 0, 1.15, -11.3));
    roomGroup.add(box(28, 0.07, 0.1, trimMat, 0, 9.1, -11.3));
    [-14.6, 14.6].forEach(x => {
      roomGroup.add(box(0.1, 0.07, 24, trimMat, x, 1.15, -1.5));
      roomGroup.add(box(0.1, 0.07, 24, trimMat, x, 9.1, -1.5));
    });

    // Ceiling with light bars
    roomGroup.add(box(30, 0.4, 26, mat(0x070d14, { roughness: 0.95 }), 0, 10.0, -1.5));
    const lampMat = glowMat(0xdbeafe, 0.85);
    [-6.4, -0.6, 5.2].forEach(z => roomGroup.add(box(11, 0.1, 0.5, lampMat, 0, 9.65, z)));

    // Stencilled wall signage
    const sign = canvasPlane(7.2, 0.9, (ctx, c) => {
      ctx.clearRect(0, 0, c.width, c.height);
      ctx.fillStyle = 'rgba(226,232,240,0.72)';
      ctx.font = 'bold ' + Math.round(c.height * 0.5) + 'px "DejaVu Sans", Arial';
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      ctx.fillText('O P E R A T I O N S   R O O M', c.width / 2, c.height * 0.52);
    }, { transparent: true, scale: 2 });
    sign.mesh.position.set(0, 8.85, -11.3);
    roomGroup.add(sign.mesh);

    const restricted = canvasPlane(2.6, 0.7, (ctx, c) => {
      ctx.clearRect(0, 0, c.width, c.height);
      ctx.strokeStyle = 'rgba(248,113,113,0.85)';
      ctx.lineWidth = Math.round(c.height * 0.06);
      ctx.strokeRect(2, 2, c.width - 4, c.height - 4);
      ctx.fillStyle = 'rgba(248,113,113,0.9)';
      ctx.font = 'bold ' + Math.round(c.height * 0.36) + 'px "DejaVu Sans", Arial';
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      ctx.fillText('RESTRICTED', c.width / 2, c.height * 0.54);
    }, { transparent: true, scale: 2 });
    restricted.mesh.position.set(-12.6, 7.6, -11.3);
    roomGroup.add(restricted.mesh);

    // Rotating hazard beacons on the side walls
    [-14.2, 14.2].forEach((x, i) => {
      roomGroup.add(box(0.22, 0.3, 0.22, mat(0x1f2937), x, 7.4, -8.4));
      const dome = new THREE.Mesh(new THREE.SphereGeometry(0.19, 12, 10), glowMat(0xef4444, 0.9));
      dome.position.set(x, 7.6, -8.4);
      roomGroup.add(dome);
      const cone = new THREE.Mesh(
        new THREE.ConeGeometry(0.55, 1.5, 16, 1, true),
        new THREE.MeshBasicMaterial({ color: 0xef4444, transparent: true, opacity: 0.12, side: THREE.DoubleSide, depthWrite: false })
      );
      cone.position.set(x, 6.9, -8.4);
      cone.rotation.z = Math.PI;
      roomGroup.add(cone);
      beacons.push({ dome, cone, phase: i * Math.PI });
    });
  }

  // ------------------------------------------------- command platform ----
  function buildDais() {
    const daisMat = mat(0x101c28, { roughness: 0.55, metalness: 0.45 });
    const dais = box(17, 0.38, 4.2, daisMat, 0, 0.19, -9.1);
    roomGroup.add(dais);

    const hazard = new THREE.MeshStandardMaterial({ map: stripeTexture('#facc15', '#111827'), roughness: 0.8 });
    const edge = box(17, 0.12, 0.3, hazard, 0, 0.2, -7.05);
    roomGroup.add(edge);

    const stepMat = mat(0x0c1620, { roughness: 0.7, metalness: 0.35 });
    roomGroup.add(box(6.4, 0.16, 0.9, stepMat, 0, 0.08, -6.6));

    // The wall screen: the channel's live numbers
    const frame = box(9.7, 5.7, 0.3, mat(0x1c2836, { roughness: 0.4, metalness: 0.7 }), 0, 5.75, -11.36);
    frame.rotation.x = 0.13;
    roomGroup.add(frame);
    const frameGlow = box(10.0, 0.12, 0.36, glowMat(0xf59e0b, 0.55), 0, 2.94, -11.2);
    roomGroup.add(frameGlow);
    const frameGlowTop = box(10.0, 0.12, 0.36, glowMat(0xf59e0b, 0.55), 0, 8.56, -11.5);
    roomGroup.add(frameGlowTop);

    bigScreen = canvasPlane(9.2, 5.2, drawChannelScreen, { scale: 2 });
    bigScreen.mesh.position.set(0, 5.75, -11.14);
    bigScreen.mesh.rotation.x = 0.13;
    roomGroup.add(bigScreen.mesh);

    // Commander portrait beside the screen
    const pFrame = box(1.9, 1.9, 0.16, glowMat(0xf59e0b, 0.35), -6.9, 5.9, -11.36);
    roomGroup.add(pFrame);
    portraitScreen = new THREE.Mesh(
      new THREE.PlaneGeometry(1.76, 1.76),
      new THREE.MeshBasicMaterial({ color: 0x0b1220 })
    );
    portraitScreen.position.set(-6.9, 5.9, -11.26);
    roomGroup.add(portraitScreen);

    // Side status console on the dais
    roomGroup.add(box(3.4, 0.85, 1.0, mat(0x16232f, { roughness: 0.6, metalness: 0.4 }), 7.4, 0.8, -8.4));
    const sideScreen = canvasPlane(3.0, 1.7, drawOpsScreen, { scale: 2 });
    sideScreen.mesh.position.set(7.4, 2.05, -8.6);
    sideScreen.mesh.rotation.x = -0.16;
    roomGroup.add(sideScreen.mesh);
    roomGroup.userData.opsScreen = sideScreen;

    // Flag
    const pole = new THREE.Mesh(new THREE.CylinderGeometry(0.045, 0.045, 4.6, 8), mat(0x334155, { metalness: 0.8, roughness: 0.3 }));
    pole.position.set(-11.6, 2.3, -8.6);
    roomGroup.add(pole);
    const flag = canvasPlane(2.3, 1.3, (ctx, c) => {
      ctx.fillStyle = '#14261a';
      ctx.fillRect(0, 0, c.width, c.height);
      ctx.strokeStyle = '#facc15';
      ctx.lineWidth = Math.round(c.height * 0.04);
      ctx.strokeRect(c.height * 0.05, c.height * 0.05, c.width - c.height * 0.1, c.height * 0.9);
      ctx.fillStyle = '#facc15';
      ctx.font = 'bold ' + Math.round(c.height * 0.34) + 'px "DejaVu Sans", Arial';
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      ctx.fillText('AI ARMY', c.width / 2, c.height * 0.44);
      ctx.fillStyle = '#22c55e';
      ctx.font = 'bold ' + Math.round(c.height * 0.16) + 'px "DejaVu Sans", Arial';
      ctx.fillText('THE RETURNING ALMANAC', c.width / 2, c.height * 0.74);
    }, { scale: 2 });
    flag.mesh.position.set(-10.4, 3.7, -8.6);
    roomGroup.add(flag.mesh);
  }


  function drawScreenOverlay(ctx, canvas) {
    if (!screenVoice) return;
    const age = (Date.now() - screenVoice.at) / 1000;
    if (age > 14) { screenVoice = null; return; }
    const W = canvas.width, H = canvas.height;
    const pulse = 0.55 + 0.45 * Math.abs(Math.sin(age * 3.2));
    const barH = Math.round(H * 0.15);
    const y = H - barH - Math.round(H * 0.04);
    ctx.save();
    ctx.fillStyle = 'rgba(4,16,11,0.94)';
    ctx.fillRect(0, y, W, barH);
    ctx.strokeStyle = 'rgba(34,197,94,' + pulse.toFixed(2) + ')';
    ctx.lineWidth = Math.max(2, Math.round(W * 0.004));
    ctx.strokeRect(ctx.lineWidth / 2, y, W - ctx.lineWidth, barH);
    ctx.textAlign = 'left';
    ctx.textBaseline = 'middle';
    ctx.fillStyle = '#4ade80';
    ctx.font = '700 ' + Math.round(barH * 0.3) + 'px system-ui, sans-serif';
    ctx.fillText('◉ TRANSMISSION', W * 0.03, y + barH * 0.3);
    ctx.fillStyle = '#eafff2';
    ctx.font = '800 ' + Math.round(barH * 0.38) + 'px system-ui, sans-serif';
    const label = ((screenVoice.rank ? screenVoice.rank + ' ' : '') + screenVoice.name).slice(0, 40);
    ctx.fillText(label, W * 0.03, y + barH * 0.7);
    ctx.restore();
  }

  function drawChannelScreen(ctx, canvas) {
    const W = canvas.width, H = canvas.height;
    const css = hexToCss(accent);
    ctx.clearRect(0, 0, W, H);

    const bg = ctx.createLinearGradient(0, 0, 0, H);
    bg.addColorStop(0, '#061019');
    bg.addColorStop(1, '#020609');
    ctx.fillStyle = bg;
    ctx.fillRect(0, 0, W, H);

    ctx.strokeStyle = 'rgba(56,189,248,0.07)';
    ctx.lineWidth = 2;
    for (let x = 0; x < W; x += W / 24) {
      ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, H); ctx.stroke();
    }
    for (let y = 0; y < H; y += H / 14) {
      ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(W, y); ctx.stroke();
    }

    const data = channelStats;
    const title = (data && data.channel && data.channel.title) || 'THE RETURNING ALMANAC';
    const live = (data && data.live) || {};
    const deltas = (data && data.deltas) || {};
    const recent = (data && data.recent) || [];
    const stale = !!(data && data.stale);
    const fmt = n => (n === null || n === undefined) ? '—' : Number(n).toLocaleString('en-US');

    // Header
    ctx.fillStyle = 'rgba(226,232,240,0.92)';
    ctx.font = 'bold ' + Math.round(H * 0.055) + 'px "Segoe UI", Roboto, "DejaVu Sans", Arial';
    ctx.textAlign = 'left';
    ctx.textBaseline = 'middle';
    ctx.fillText(title.toUpperCase(), W * 0.035, H * 0.085);

    ctx.textAlign = 'right';
    ctx.fillStyle = stale ? '#f59e0b' : '#ef4444';
    ctx.beginPath();
    ctx.arc(W * 0.905, H * 0.085, H * 0.017, 0, Math.PI * 2);
    ctx.fill();
    ctx.fillStyle = stale ? '#fbbf24' : '#fca5a5';
    ctx.font = 'bold ' + Math.round(H * 0.045) + 'px "Segoe UI", Roboto, "DejaVu Sans", Arial';
    ctx.fillText(stale ? 'OFFLINE' : 'LIVE', W * 0.885, H * 0.087);

    ctx.strokeStyle = 'rgba(148,163,184,0.35)';
    ctx.lineWidth = 2;
    ctx.beginPath(); ctx.moveTo(W * 0.035, H * 0.135); ctx.lineTo(W * 0.965, H * 0.135); ctx.stroke();

    // Three headline numbers
    const stats = [
      { label: 'SUBSCRIBERS', ar: 'مشترك', value: fmt(live.subscribers), delta: deltas.d7 && deltas.d7.subscribers },
      { label: 'TOTAL VIEWS', ar: 'مشاهدة', value: fmt(live.views), delta: deltas.h24 && deltas.h24.views },
      { label: 'VIDEOS', ar: 'فيديو', value: fmt(live.videos), delta: deltas.d7 && deltas.d7.videos }
    ];
    const colW = W * 0.31;
    stats.forEach((s, i) => {
      const x = W * 0.035 + i * colW;
      const y = H * 0.2;
      ctx.fillStyle = 'rgba(148,163,184,0.95)';
      ctx.font = 'bold ' + Math.round(H * 0.032) + 'px "Segoe UI", Roboto, "DejaVu Sans", Arial';
      ctx.textAlign = 'left';
      ctx.fillText(s.label, x, y);
      ctx.fillStyle = i === 0 ? css : '#e2e8f0';
      ctx.font = 'bold ' + Math.round(H * 0.115) + 'px "Segoe UI", Roboto, "DejaVu Sans", Arial';
      ctx.fillText(s.value, x, y + H * 0.1);
      ctx.fillStyle = 'rgba(148,163,184,0.7)';
      ctx.font = Math.round(H * 0.032) + 'px "Segoe UI", Roboto, "DejaVu Sans", Arial';
      ctx.fillText(s.ar, x, y + H * 0.175);
      if (s.delta !== null && s.delta !== undefined) {
        ctx.fillStyle = s.delta >= 0 ? '#4ade80' : '#f87171';
        ctx.font = 'bold ' + Math.round(H * 0.034) + 'px "Segoe UI", Roboto, "DejaVu Sans", Arial';
        ctx.fillText((s.delta >= 0 ? '▲ +' : '▼ ') + s.delta, x + W * 0.185, y + H * 0.02);
      }
    });

    // Recent uploads bar chart
    const chartTop = H * 0.56, chartBottom = H * 0.9, chartLeft = W * 0.035, chartRight = W * 0.965;
    const bars = recent.slice(0, 12).reverse();
    ctx.fillStyle = 'rgba(148,163,184,0.95)';
    ctx.font = 'bold ' + Math.round(H * 0.03) + 'px "Segoe UI", Roboto, "DejaVu Sans", Arial';
    ctx.textAlign = 'left';
    ctx.fillText('LAST ' + bars.length + ' UPLOADS', chartLeft, chartTop - H * 0.045);
    if (!bars.length) {
      ctx.fillStyle = 'rgba(148,163,184,0.65)';
      ctx.font = Math.round(H * 0.036) + 'px "Segoe UI", Roboto, "DejaVu Sans", Arial';
      ctx.fillText(stale ? 'Waiting for the channel link…' : 'No uploads reported', chartLeft, chartTop + H * 0.1);
    } else {
      const maxV = Math.max.apply(null, bars.map(b => b.views || 0).concat([1]));
      const gap = (chartRight - chartLeft) / bars.length;
      bars.forEach((b, i) => {
        if (b.views === null || b.views === undefined) return;
        const bh = ((b.views || 0) / maxV) * (chartBottom - chartTop);
        const x = chartLeft + i * gap + gap * 0.18;
        const w = gap * 0.64;
        const grad = ctx.createLinearGradient(0, chartBottom - bh, 0, chartBottom);
        grad.addColorStop(0, css);
        grad.addColorStop(1, 'rgba(56,189,248,0.25)');
        ctx.fillStyle = grad;
        ctx.fillRect(x, chartBottom - bh, w, Math.max(bh, 3));
        ctx.fillStyle = 'rgba(226,232,240,0.9)';
        ctx.font = 'bold ' + Math.round(H * 0.026) + 'px "Segoe UI", Roboto, "DejaVu Sans", Arial';
        ctx.textAlign = 'center';
        ctx.fillText(String(b.views), x + w / 2, chartBottom - bh - H * 0.022);
      });
    }
    ctx.strokeStyle = 'rgba(148,163,184,0.3)';
    ctx.beginPath(); ctx.moveTo(chartLeft, chartBottom); ctx.lineTo(chartRight, chartBottom); ctx.stroke();

    // Footer: last upload + update time
    const latest = recent[0];
    ctx.textAlign = 'left';
    ctx.fillStyle = 'rgba(226,232,240,0.85)';
    ctx.font = Math.round(H * 0.031) + 'px "Segoe UI", Roboto, "DejaVu Sans", Arial';
    let footer = latest ? ('LATEST · ' + latest.title + ' · ' + (latest.views === null || latest.views === undefined ? 'views n/a' : fmt(latest.views) + ' views')) : 'Awaiting channel data';
    if (footer.length > 62) footer = footer.slice(0, 61) + '…';
    ctx.fillText(footer, chartLeft, H * 0.955);
    if (data && data.updated_at) {
      const d = new Date(data.updated_at);
      const stamp = isNaN(d.getTime()) ? '' : d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
      ctx.textAlign = 'right';
      ctx.fillStyle = 'rgba(148,163,184,0.8)';
      ctx.fillText('UPDATED ' + stamp, chartRight, H * 0.955);
    }
  
    drawScreenOverlay(ctx, canvas);
  }

  function drawOpsScreen(ctx, canvas) {
    const W = canvas.width, H = canvas.height;
    ctx.clearRect(0, 0, W, H);
    ctx.fillStyle = '#050b12';
    ctx.fillRect(0, 0, W, H);
    const ops = (roomGroup && roomGroup.userData.ops) || {};
    ctx.fillStyle = '#38bdf8';
    ctx.font = 'bold ' + Math.round(H * 0.13) + 'px "Segoe UI", Roboto, "DejaVu Sans", Arial';
    ctx.textAlign = 'left';
    ctx.textBaseline = 'middle';
    ctx.fillText('BASE STATUS', W * 0.06, H * 0.16);
    const rows = [
      ['PERSONNEL', ops.agents],
      ['ON DUTY', ops.working],
      ['OPEN TASKS', ops.tasks],
      ['PERMITS', ops.approvals]
    ];
    rows.forEach((r, i) => {
      const y = H * (0.36 + i * 0.16);
      ctx.fillStyle = 'rgba(148,163,184,0.9)';
      ctx.font = Math.round(H * 0.1) + 'px "Segoe UI", Roboto, "DejaVu Sans", Arial';
      ctx.fillText(r[0], W * 0.06, y);
      ctx.fillStyle = '#e2e8f0';
      ctx.font = 'bold ' + Math.round(H * 0.12) + 'px "Segoe UI", Roboto, "DejaVu Sans", Arial';
      ctx.textAlign = 'right';
      ctx.fillText(r[1] === undefined || r[1] === null ? '—' : String(r[1]), W * 0.94, y);
      ctx.textAlign = 'left';
    });
  }

  // --------------------------------------------------------- dressing ----
  function buildProps() {
    const crateMat = mat(0x3f4a2e, { roughness: 0.85, metalness: 0.1 });
    const crateEdge = mat(0x2a3320, { roughness: 0.9 });
    const crate = (x, z, s, ry) => {
      const g = new THREE.Group();
      g.add(box(s, s * 0.8, s * 0.9, crateMat, 0, s * 0.4, 0));
      g.add(box(s * 1.02, s * 0.1, s * 0.92, crateEdge, 0, s * 0.66, 0));
      g.add(box(s * 1.02, s * 0.1, s * 0.92, crateEdge, 0, s * 0.16, 0));
      g.position.set(x, 0, z);
      g.rotation.y = ry || 0;
      propsGroup.add(g);
    };
    crate(-12.2, -5.4, 0.9, 0.3);
    crate(-11.4, -4.4, 0.7, -0.2);
    crate(12.2, -5.2, 0.85, -0.35);
    crate(12.6, 1.4, 0.75, 0.15);

    // Sandbag barricades
    const sandMat = mat(0x6b6249, { roughness: 0.95, metalness: 0.05 });
    const sandbag = (x, y, z, ry) => {
      const m = new THREE.Mesh(new THREE.SphereGeometry(0.32, 8, 6), sandMat);
      m.scale.set(1.35, 0.62, 0.85);
      m.position.set(x, y, z);
      m.rotation.y = ry || 0;
      propsGroup.add(m);
    };
    for (let i = 0; i < 4; i++) sandbag(-12.4 + i * 0.62, 0.2, 3.6, 0.1 * i);
    for (let i = 0; i < 3; i++) sandbag(-12.4 + i * 0.62, 0.2, 4.35, -0.08 * i);
    for (let i = 0; i < 4; i++) sandbag(12.4 - i * 0.62, 0.2, 5.4, 0.1 * i);

    // Radar mast in the corner
    const tower = new THREE.Group();
    tower.position.set(11.9, 0, -9.2);
    const mast = new THREE.Mesh(new THREE.CylinderGeometry(0.13, 0.22, 3.4, 12), mat(0x334155, { metalness: 0.7, roughness: 0.35 }));
    mast.position.y = 1.7;
    tower.add(mast);
    radarDish = new THREE.Mesh(
      new THREE.ConeGeometry(0.8, 0.5, 18, 1, true),
      new THREE.MeshStandardMaterial({ color: 0x22c55e, emissive: 0x22c55e, emissiveIntensity: 0.22, wireframe: true })
    );
    radarDish.position.y = 3.6;
    radarDish.rotation.z = Math.PI / 2.6;
    tower.add(radarDish);
    propsGroup.add(tower);

    // Cable coils on the floor
    const cableMat = mat(0x0f1a24, { roughness: 0.9 });
    [[-8.9, 6.4, 0.5], [8.4, 6.9, 0.42], [-3.4, 7.9, 0.34]].forEach(([x, z, r]) => {
      const coil = new THREE.Mesh(new THREE.TorusGeometry(r, 0.045, 6, 24), cableMat);
      coil.rotation.x = Math.PI / 2;
      coil.position.set(x, 0.05, z);
      propsGroup.add(coil);
    });
  }

  // ------------------------------------------------------------ desks ----
  function createDesk(station, screenColor) {
    const g = new THREE.Group();
    g.position.set(station.x, 0, station.z);

    const topMat = mat(0x1b2b3a, { roughness: 0.5, metalness: 0.45 });
    const frameMat = mat(0x0e1822, { roughness: 0.6, metalness: 0.5 });
    g.add(box(DESK.w, 0.09, DESK.d, topMat, 0, DESK.h, 0));
    g.add(box(DESK.w * 0.98, 0.06, DESK.d * 0.9, frameMat, 0, DESK.h - 0.07, 0));
    [[-1, -1], [1, -1], [-1, 1], [1, 1]].forEach(([sx, sz]) => {
      g.add(box(0.09, DESK.h - 0.1, 0.09, frameMat, sx * (DESK.w / 2 - 0.14), (DESK.h - 0.1) / 2, sz * (DESK.d / 2 - 0.16)));
    });
    const ledMat = glowMat(screenColor, 0.75);
    g.add(box(DESK.w * 0.92, 0.05, 0.05, ledMat, 0, DESK.h - 0.16, DESK.d / 2 - 0.02));

    // Dual monitors, screens facing the room
    const bezelMat = mat(0x0a1219, { roughness: 0.4, metalness: 0.6 });
    const screenMat = new THREE.MeshStandardMaterial({
      color: screenColor, emissive: screenColor, emissiveIntensity: 0.95, roughness: 0.25, metalness: 0.1
    });
    monitorScreens.push({ material: screenMat, phase: Math.random() * Math.PI * 2, base: screenColor });

    const makeMonitor = (w, h, x, ry) => {
      const m = new THREE.Group();
      m.position.set(x, DESK.h + 0.06, 0.22);
      m.rotation.y = ry;
      m.add(box(w + 0.08, h + 0.08, 0.05, bezelMat, 0, h / 2 + 0.2, 0));
      const panel = new THREE.Mesh(new THREE.PlaneGeometry(w, h), screenMat);
      panel.position.set(0, h / 2 + 0.2, 0.035);
      m.add(panel);
      m.add(box(0.07, 0.2, 0.07, bezelMat, 0, 0.1, 0));
      m.rotation.x = -0.1;
      return m;
    };
    g.add(makeMonitor(1.16, 0.68, -0.6, 0.16));
    g.add(makeMonitor(0.92, 0.56, 0.62, -0.2));

    // Keyboard, papers, mug
    g.add(box(0.95, 0.035, 0.3, mat(0x111c26, { roughness: 0.7 }), 0, DESK.h + 0.07, 0.56));
    g.add(box(0.32, 0.01, 0.44, mat(0xd6d3c7, { roughness: 0.95 }), -1.05, DESK.h + 0.05, 0.5));
    const mug = new THREE.Mesh(new THREE.CylinderGeometry(0.07, 0.06, 0.14, 10), mat(0x2f4f3e, { roughness: 0.8 }));
    mug.position.set(1.15, DESK.h + 0.12, 0.55);
    g.add(mug);

    // Operator chair
    const chairMat = mat(0x16222c, { roughness: 0.7, metalness: 0.3 });
    g.add(box(0.62, 0.08, 0.6, chairMat, 0, 0.5, -0.62));
    g.add(box(0.62, 0.62, 0.08, chairMat, 0, 0.82, -0.92));
    const post = new THREE.Mesh(new THREE.CylinderGeometry(0.05, 0.05, 0.42, 8), mat(0x2b3a48, { metalness: 0.7 }));
    post.position.set(0, 0.26, -0.62);
    g.add(post);
    return g;
  }

  // ---------------------------------------------------------- soldiers ----
  function createSoldier(agent, index, station) {
    const group = new THREE.Group();
    const rank = String(agent.rank || 'Soldier').toLowerCase();
    const stripes = RANK_STRIPES[rank] === undefined ? 1 : RANK_STRIPES[rank];
    const isLeader = !!agent.is_leader;

    const uniformColor = isLeader ? 0x4a5a33 : [0x3d5c49, 0x47543a, 0x35505f, 0x4b5039][index % 4];
    const uniformMat = mat(uniformColor, { roughness: 0.78, metalness: 0.12 });
    const vestMat = mat(0x1a241c, { roughness: 0.85, metalness: 0.1 });
    const skinMat = mat(0xc99a76, { roughness: 0.72 });
    const bootMat = mat(0x131a12, { roughness: 0.9 });
    const rankMat = glowMat(isLeader ? 0xf59e0b : 0xfacc15, 0.55);
    const patchMat = glowMat(0x38bdf8, 0.4);

    // Legs: hip pivot -> knee pivot, so the same rig can stand or sit
    const legs = [];
    [-0.17, 0.17].forEach(x => {
      const hip = new THREE.Group();
      hip.position.set(x, 0.92, 0);
      hip.add(box(0.23, 0.44, 0.25, uniformMat, 0, -0.22, 0));
      const knee = new THREE.Group();
      knee.position.set(0, -0.44, 0);
      knee.add(box(0.2, 0.4, 0.22, uniformMat, 0, -0.2, 0));
      knee.add(box(0.24, 0.13, 0.34, bootMat, 0, -0.43, 0.05));
      hip.add(knee);
      group.add(hip);
      legs.push({ hip, knee });
    });

    // Torso, vest, belt, rank insignia
    group.add(box(0.64, 0.62, 0.34, uniformMat, 0, 1.26, 0));
    group.add(box(0.68, 0.42, 0.4, vestMat, 0, 1.3, 0));
    [-0.36, 0.36].forEach(x => group.add(box(0.16, 0.14, 0.36, vestMat, x, 1.5, 0)));
    group.add(box(0.66, 0.1, 0.36, bootMat, 0, 0.98, 0));
    for (let i = 0; i < stripes; i++) {
      group.add(box(0.11, 0.028, 0.02, rankMat, -0.19, 1.44 - i * 0.055, 0.185));
    }
    group.add(box(0.12, 0.1, 0.02, patchMat, 0.19, 1.38, 0.185));

    // Head with helmet and glowing visor band
    const head = new THREE.Group();
    head.position.y = 1.72;
    head.add(box(0.32, 0.32, 0.32, skinMat, 0, 0, 0));
    const helmet = new THREE.Mesh(
      new THREE.SphereGeometry(0.235, 14, 10, 0, Math.PI * 2, 0, Math.PI * 0.62),
      mat(0x2c3a26, { roughness: 0.88 })
    );
    helmet.position.y = 0.045;
    head.add(helmet);
    head.add(box(0.33, 0.05, 0.06, glowMat(isLeader ? 0xf59e0b : 0x22c55e, 0.7), 0, 0.02, 0.165));
    [-0.08, 0.08].forEach(x => head.add(box(0.05, 0.04, 0.02, mat(0x0b1014), x, -0.03, 0.17)));
    if (isLeader) {
      const cap = new THREE.Mesh(new THREE.CylinderGeometry(0.2, 0.21, 0.1, 12), mat(0x1f2a18, { roughness: 0.8 }));
      cap.position.y = 0.2;
      head.add(cap);
      head.add(box(0.3, 0.03, 0.12, glowMat(0xf59e0b, 0.5), 0, 0.16, 0.16));
    }
    group.add(head);

    // Arms: shoulder pivot -> elbow pivot
    const makeArm = side => {
      const shoulder = new THREE.Group();
      shoulder.position.set(side * 0.42, 1.5, 0);
      shoulder.add(box(0.16, 0.34, 0.18, uniformMat, 0, -0.17, 0));
      const elbow = new THREE.Group();
      elbow.position.set(0, -0.34, 0);
      elbow.add(box(0.14, 0.3, 0.16, uniformMat, 0, -0.15, 0));
      elbow.add(box(0.13, 0.11, 0.13, skinMat, 0, -0.32, 0));
      shoulder.add(elbow);
      group.add(shoulder);
      return { shoulder, elbow };
    };
    const rightArm = makeArm(1);
    const leftArm = makeArm(-1);

    // Rifle, slung while standing
    const rifle = new THREE.Group();
    rifle.position.set(0.34, 0.92, -0.12);
    rifle.rotation.z = 0.22;
    rifle.add(box(0.06, 0.86, 0.09, mat(0x14181c, { metalness: 0.7, roughness: 0.4 }), 0, 0, 0));
    rifle.add(box(0.05, 0.28, 0.07, mat(0x0d1114), 0, 0.5, 0));
    rifle.visible = false;
    group.add(rifle);

    // Station glow ring
    const ring = new THREE.Mesh(
      new THREE.RingGeometry(0.42, 0.56, 28),
      new THREE.MeshBasicMaterial({ color: isLeader ? 0xf59e0b : accent, transparent: true, opacity: 0.6, side: THREE.DoubleSide })
    );
    ring.rotation.x = -Math.PI / 2;
    ring.position.y = 0.02;
    group.add(ring);

    group.position.set(station.pos.x, 0, station.pos.z);
    group.rotation.y = 0;

    return {
      id: agent.id,
      agent,
      group,
      head,
      legs,
      rightArm,
      leftArm,
      ring,
      rifle,
      station,
      state: agent.working ? 'working' : 'idle',
      timer: 0,
      talk: 0,
      lookAt: 0,
      seated: false
    };
  }

  // ------------------------------------------------- station layout ----
  let stationCount = 0;

  function layoutStations(count) {
    const cols = Math.min(6, Math.max(1, count));
    const rows = Math.max(1, Math.ceil(count / cols));
    const xGap = Math.min(4.4, 24 / Math.max(1, cols));
    const zGap = Math.min(3.3, 11.5 / Math.max(1, rows));
    const zStart = -6.4;
    const stations = [];
    for (let i = 0; i < count; i++) {
      const row = Math.floor(i / cols);
      const inRow = Math.min(cols, count - row * cols);
      const col = i % cols;
      const x = (col - (inRow - 1) / 2) * xGap;
      const z = zStart + row * zGap;
      stations.push({ x, z, index: i, row, rows, pos: new THREE.Vector3(x, 0, z - 1.05) });
    }
    return stations;
  }

  function clearStationGroup(group) {
    while (group.children.length) {
      const child = group.children.pop();
      child.traverse(obj => {
        if (obj.geometry) obj.geometry.dispose();
      });
    }
  }

  function syncSoldiers(agents) {
    if (!initialized) init();
    if (!scene || !desksGroup) return;
    const list = (agents || []).filter(Boolean);

    if (list.length !== stationCount) {
      clearStationGroup(desksGroup);
      soldierRigs.forEach(rig => scene.remove(rig.group));
      soldierRigs.clear();
      monitorScreens.length = 0;
      if (labelsContainer) labelsContainer.innerHTML = '';
      stationCount = list.length;
      const stations = layoutStations(stationCount);
      stations.forEach((station, i) => {
        const color = SCREEN_COLORS[i % SCREEN_COLORS.length];
        desksGroup.add(createDesk(station, color));
      });
      list.forEach((agent, i) => addSoldier(agent, i, stations[i]));
    } else {
      list.forEach((agent, i) => {
        const rig = soldierRigs.get(agent.id);
        if (rig) {
          rig.agent = agent;
          rig.state = rig.state === 'speaking' ? 'speaking' : (agent.working ? 'working' : 'idle');
          updateLabel(rig);
        } else {
          addSoldier(agent, i, layoutStations(stationCount)[i]);
        }
      });
    }
    updateOpsStats();
  }

  function addSoldier(agent, index, station) {
    const rig = createSoldier(agent, index, station);
    scene.add(rig.group);
    soldierRigs.set(agent.id, rig);

    if (labelsContainer) {
      const el = document.createElement('div');
      el.className = 'soldier-label';
      el.id = 's-label-' + agent.id;
      el.innerHTML = '<div class="s-name"></div>';
      el.onclick = () => { if (window.openAgentModal) window.openAgentModal(agent.id); };
      labelsContainer.appendChild(el);
      rig.labelEl = el;
      rig.labelText = el.querySelector('.s-name');
    }
    updateLabel(rig);
  }

  function pairPartners(id) {
    return pairs.filter(p => p.a === id || p.b === id);
  }

  function isPaired(id) {
    return pairPartners(id).length > 0;
  }

  function updateLabel(rig) {
    if (!rig.labelText) return;
    const a = rig.agent || {};
    const dot = rig.state === 'speaking' ? '🗣️' : (rig.state === 'working' ? '🟢' : '⚪');
    const partners = pairPartners(rig.id).map(p => {
      const other = soldierRigs.get(p.a === rig.id ? p.b : p.a);
      return other && other.agent ? other.agent.name : '';
    }).filter(Boolean);
    const link = partners.length ? ' ⇄ ' + partners.join(', ') : '';
    rig.labelText.textContent = dot + ' ' + (a.is_leader ? '⭐ ' : '') + (a.rank || 'Soldier') + ' ' + (a.name || '') + link;
    rig.labelText.classList.toggle('paired', isPaired(rig.id));
    rig.labelText.classList.toggle('busy', rig.state === 'working');
    rig.labelText.classList.toggle('talking', rig.state === 'speaking');
  }

  function setPairs(list) {
    const now = Date.now();
    pairs = (list || [])
      .filter(p => Array.isArray(p) && p.length >= 2 && p[0] && p[1] && Number(p[0]) !== Number(p[1]))
      .map(p => ({ a: Number(p[0]), b: Number(p[1]), until: now + PAIR_TTL_MS }));
    rebuildPairBeams();
    soldierRigs.forEach(rig => updateLabel(rig));
  }

  function clearPairGroup() {
    if (pairChips) {
      while (pairChips.children.length) {
        const c = pairChips.children.pop();
        if (c.material) c.material.dispose();
      }
    }
    if (!pairGroup) return;
    while (pairGroup.children.length) {
      const child = pairGroup.children.pop();
      if (child.geometry) child.geometry.dispose();
      if (child.material) child.material.dispose();
    }
  }

  function rebuildPairBeams() {
    if (!pairGroup) return;
    clearPairGroup();
    const beamMat = new THREE.MeshBasicMaterial({
      color: 0x22d3ee, transparent: true, opacity: 0.5, blending: THREE.AdditiveBlending, depthWrite: false
    });
    pairs.forEach(pair => {
      const a = soldierRigs.get(pair.a), b = soldierRigs.get(pair.b);
      if (!a || !b) return;
      const start = new THREE.Vector3(a.station.pos.x, 1.25, a.station.pos.z);
      const end = new THREE.Vector3(b.station.pos.x, 1.25, b.station.pos.z);
      const mid = start.clone().add(end).multiplyScalar(0.5);
      mid.y = 2.9;
      const curve = new THREE.QuadraticBezierCurve3(start, mid, end);
      const tube = new THREE.Mesh(new THREE.TubeGeometry(curve, 26, 0.035, 6, false), beamMat);
      pairGroup.add(tube);
      const chipText = (a.agent.name || 'A') + '  ⇄  ' + (b.agent.name || 'B');
      const chip = makeChip(chipText);
      chip.position.set(mid.x, 3.35, mid.z);
      if (pairChips) pairChips.add(chip);
      [start, end].forEach(pt => {
        const node = new THREE.Mesh(new THREE.SphereGeometry(0.11, 10, 8), beamMat);
        node.position.copy(pt);
        pairGroup.add(node);
      });
    });
  }

  function makeChip(text) {
    const canvas = document.createElement('canvas');
    canvas.width = 640;
    canvas.height = 128;
    const ctx = canvas.getContext('2d');
    ctx.fillStyle = 'rgba(3,12,18,0.88)';
    const r = 44;
    ctx.beginPath();
    ctx.moveTo(r, 8);
    ctx.arcTo(632, 8, 632, 120, r);
    ctx.arcTo(632, 120, 8, 120, r);
    ctx.arcTo(8, 120, 8, 8, r);
    ctx.arcTo(8, 8, 632, 8, r);
    ctx.closePath();
    ctx.fill();
    ctx.strokeStyle = 'rgba(34,211,238,0.9)';
    ctx.lineWidth = 5;
    ctx.stroke();
    ctx.fillStyle = '#cffafe';
    ctx.font = 'bold 46px "Segoe UI", Roboto, "DejaVu Sans", Arial';
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    let label = text;
    while (ctx.measureText(label).width > 580 && label.length > 6) label = label.slice(0, -2);
    ctx.fillText(label, 320, 68);
    const tex = new THREE.CanvasTexture(canvas);
    tex.colorSpace = THREE.SRGBColorSpace;
    const sprite = new THREE.Sprite(new THREE.SpriteMaterial({ map: tex, transparent: true, depthWrite: false }));
    sprite.scale.set(3.1, 0.62, 1);
    return sprite;
  }

  function refreshPairMarkers(t) {
    soldierRigs.forEach(rig => {
      const paired = isPaired(rig.id);
      if (!rig.pairMarker) {
        const marker = new THREE.Mesh(
          new THREE.OctahedronGeometry(0.15, 0),
          new THREE.MeshStandardMaterial({ color: 0x22d3ee, emissive: 0x22d3ee, emissiveIntensity: 0.9, roughness: 0.3 })
        );
        marker.visible = false;
        rig.group.add(marker);
        rig.pairMarker = marker;
      }
      rig.pairMarker.visible = paired;
      if (paired) {
        rig.pairMarker.position.set(0, 2.5 + Math.sin(t * 3) * 0.07 - rig.group.position.y, 0);
        rig.pairMarker.rotation.y = t * 1.4;
      }
    });
  }

  // ------------------------------------------------------ speech panel ----
  let speechPanel = null;

  function ensureSpeechPanel() {
    if (speechPanel) return speechPanel;
    speechPanel = canvasPlane(5.2, 2.6, null, { transparent: true, scale: 2 });
    speechPanel.material.transparent = true;
    speechPanel.material.opacity = 0;
    speechPanel.material.depthWrite = false;
    speechPanel.mesh.visible = false;
    speechPanel.mesh.renderOrder = 5;
    scene.add(speechPanel.mesh);
    return speechPanel;
  }

  function drawSpeech(name, rank, text) {
    const panel = ensureSpeechPanel();
    const ctx = panel.ctx, W = panel.canvas.width, H = panel.canvas.height;
    ctx.clearRect(0, 0, W, H);

    const pad = H * 0.12;
    const r = H * 0.1;
    ctx.beginPath();
    ctx.moveTo(pad + r, pad);
    ctx.arcTo(W - pad, pad, W - pad, H - pad, r);
    ctx.arcTo(W - pad, H - pad, pad, H - pad, r);
    ctx.arcTo(pad, H - pad, pad, pad, r);
    ctx.arcTo(pad, pad, W - pad, pad, r);
    ctx.closePath();
    const grad = ctx.createLinearGradient(0, 0, 0, H);
    grad.addColorStop(0, 'rgba(6,18,26,0.96)');
    grad.addColorStop(1, 'rgba(3,9,14,0.96)');
    ctx.fillStyle = grad;
    ctx.fill();
    ctx.strokeStyle = 'rgba(250,204,21,0.85)';
    ctx.lineWidth = Math.max(3, H * 0.012);
    ctx.stroke();

    // pointer tail
    ctx.beginPath();
    ctx.moveTo(W / 2 - H * 0.07, H - pad);
    ctx.lineTo(W / 2, H - pad * 0.15);
    ctx.lineTo(W / 2 + H * 0.07, H - pad);
    ctx.closePath();
    ctx.fillStyle = 'rgba(6,18,26,0.96)';
    ctx.fill();

    // header
    ctx.textAlign = 'left';
    ctx.textBaseline = 'middle';
    ctx.fillStyle = '#facc15';
    ctx.font = 'bold ' + Math.round(H * 0.085) + 'px "Segoe UI", Roboto, "DejaVu Sans", Arial';
    ctx.fillText(String(rank || 'Soldier').toUpperCase() + '  ·  ' + String(name || ''), pad * 1.6, pad * 1.9);

    // body
    const hasArabic = /[\u0600-\u06FF]/.test(text || '');
    ctx.direction = hasArabic ? 'rtl' : 'ltr';
    ctx.textAlign = hasArabic ? 'right' : 'left';
    ctx.fillStyle = '#e8eef6';
    let size = Math.round(H * 0.098);
    const maxWidth = W - pad * 3.2;
    let lines = [];
    for (let attempt = 0; attempt < 6; attempt++) {
      ctx.font = size + 'px "Segoe UI", Roboto, "DejaVu Sans", Arial';
      lines = wrapText(ctx, text || '', maxWidth);
      if (lines.length <= 4) break;
      size = Math.round(size * 0.9);
    }
    if (lines.length > 5) {
      lines = lines.slice(0, 5);
      lines[4] = lines[4].replace(/.{0,3}$/, '…');
    }
    const lineH = size * 1.32;
    const startY = pad * 2.5 + size * 0.9;
    lines.forEach((line, i) => {
      ctx.fillText(line, hasArabic ? W - pad * 1.6 : pad * 1.6, startY + i * lineH);
    });
    panel.texture.needsUpdate = true;
    return panel;
  }

  function wrapText(ctx, text, maxWidth) {
    const words = String(text).replace(/\s+/g, ' ').trim().split(' ');
    const lines = [];
    let line = '';
    words.forEach(word => {
      const candidate = line ? line + ' ' + word : word;
      if (ctx.measureText(candidate).width > maxWidth && line) {
        lines.push(line);
        line = word;
      } else {
        line = candidate;
      }
    });
    if (line) lines.push(line);
    return lines;
  }

  // -------------------------------------------------------- public API ----
  let speechTarget = null;

  function speak(agentId, text) {
    const rig = soldierRigs.get(agentId) || soldierRigs.get(Number(agentId));
    const message = String(text || '').trim();
    if (!rig || !message) { triggerSalute(null, message || 'أمرك يا فندم! 🫡'); return; }
    soldierRigs.forEach(r => {
      if (r !== rig && r.state === 'speaking') { r.state = r.agent.working ? 'working' : 'idle'; r.timer = 0; }
    });
    rig.state = 'speaking';
    rig.timer = Math.max(8, Math.min(18, 6 + message.length * 0.05));
    const panel = drawSpeech(rig.agent.name, rig.agent.rank, message);
    panel.mesh.visible = true;
    panel.material.opacity = 1;
    speechTarget = rig;
    lastCaption = { text: message, at: Date.now() };
    screenVoice = { name: rig.agent.name, rank: rig.agent.rank, at: Date.now() };
    if (bigScreen) {
      const paint = () => {
        if (!screenVoice) return;
        drawChannelScreen(bigScreen.ctx, bigScreen.canvas);
        bigScreen.texture.needsUpdate = true;
        if (screenVoice && Date.now() - screenVoice.at < 14000) setTimeout(paint, 420);
      };
      paint();
    }
    window.dispatchEvent(new CustomEvent('army3d:speak', {
      detail: { id: rig.id, name: rig.agent.name, rank: rig.agent.rank, text: message }
    }));
  }

  function triggerSalute(agentIds, message) {
    const ids = agentIds && agentIds.length ? agentIds.map(Number) : null;
    let any = false;
    soldierRigs.forEach((rig, id) => {
      if (ids && ids.indexOf(Number(id)) === -1) return;
      if (rig.state === 'speaking') return;
      rig.state = 'salute';
      rig.timer = 2.6;
      any = true;
    });
    if (any && message) {
      window.dispatchEvent(new CustomEvent('army3d:speak', {
        detail: { id: null, name: '', rank: '', text: message }
      }));
    }
  }

  function setChannelStats(data) {
    channelStats = data || null;
    if (bigScreen) {
      drawChannelScreen(bigScreen.ctx, bigScreen.canvas);
      bigScreen.texture.needsUpdate = true;
    }
    window.dispatchEvent(new CustomEvent('army3d:channel', { detail: data || null }));
  }

  function setOpsStats(stats) {
    if (!roomGroup) return;
    roomGroup.userData.ops = Object.assign({}, roomGroup.userData.ops || {}, stats || {});
    updateOpsStats();
  }

  function updateOpsStats() {
    if (!roomGroup) return;
    const ops = roomGroup.userData.ops || (roomGroup.userData.ops = {});
    ops.agents = soldierRigs.size;
    let working = 0;
    soldierRigs.forEach(rig => { if (rig.state === 'working') working++; });
    ops.working = working;
    const screen = roomGroup.userData.opsScreen;
    if (screen) {
      drawOpsScreen(screen.ctx, screen.canvas);
      screen.texture.needsUpdate = true;
    }
  }

  function setCommanderAvatar(url) {
    if (!portraitScreen || !url || typeof THREE === 'undefined') return;
    new THREE.TextureLoader().load(url + '?t=' + Date.now(), tex => {
      tex.colorSpace = THREE.SRGBColorSpace;
      portraitScreen.material = new THREE.MeshBasicMaterial({ map: tex });
      portraitScreen.material.needsUpdate = true;
    });
  }

  function setHallTheme(hexColor) {
    const c = parseInt(String(hexColor || '#22c55e').replace('#', ''), 16) || 0x22c55e;
    accent = c;
    if (!initialized) return;
    const grid = roomGroup && roomGroup.userData.grid;
    if (grid) {
      grid.material.color = new THREE.Color(c);
      grid.material.needsUpdate = true;
    }
    soldierRigs.forEach(rig => {
      if (rig.ring && rig.state !== 'speaking') rig.ring.material.color.setHex(c);
    });
    if (bigScreen) {
      drawChannelScreen(bigScreen.ctx, bigScreen.canvas);
      bigScreen.texture.needsUpdate = true;
    }
  }

  // -------------------------------------------------------- rendering ----
  function init() {
    const container = document.getElementById('army3dStage');
    if (!container || typeof THREE === 'undefined' || initialized) return;
    initialized = true;

    labelsContainer = document.getElementById('army3dLabels');
    const w = container.clientWidth || 900;
    const h = container.clientHeight || 390;

    scene = new THREE.Scene();
    scene.background = new THREE.Color(0x050a10);
    scene.fog = new THREE.FogExp2(0x050a10, 0.016);

    camera = new THREE.PerspectiveCamera(36, w / h, 0.1, 200);
    fitCameraToAspect(w / h);

    renderer = new THREE.WebGLRenderer({ antialias: true, alpha: false });
    renderer.setSize(w, h);
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.setClearColor(0x050a10, 1);
    container.insertBefore(renderer.domElement, container.firstChild);

    scene.add(new THREE.AmbientLight(0xcfe3f5, 1.05));
    const key = new THREE.DirectionalLight(0xffffff, 1.35);
    key.position.set(7, 15, 11);
    scene.add(key);
    const rim = new THREE.DirectionalLight(0x38bdf8, 0.55);
    rim.position.set(-9, 9, -13);
    scene.add(rim);
    const daisLight = new THREE.PointLight(0xf59e0b, 1.7, 30);
    daisLight.position.set(0, 5.4, -7.4);
    scene.add(daisLight);
    const frontLight = new THREE.PointLight(0x22c55e, 1.1, 30);
    frontLight.position.set(0, 4.6, 8.4);
    scene.add(frontLight);
    const screenLight = new THREE.PointLight(0x38bdf8, 1.3, 24);
    screenLight.position.set(0, 5.2, -9.6);
    scene.add(screenLight);

    roomGroup = new THREE.Group();
    desksGroup = new THREE.Group();
    propsGroup = new THREE.Group();
    pairGroup = new THREE.Group();
    pairChips = new THREE.Group();
    scene.add(roomGroup);
    scene.add(desksGroup);
    scene.add(propsGroup);
    scene.add(pairGroup);
    scene.add(pairChips);

    buildFloorAndWalls();
    buildDais();
    buildProps();
    updateOpsStats();

    const dom = renderer.domElement;
    dom.style.touchAction = 'pan-y';
    dom.addEventListener('pointerdown', e => {
      dragging = true;
      isDragging = true;
      prevX = e.clientX;
      prevY = e.clientY;
    });
    window.addEventListener('pointerup', () => { dragging = false; isDragging = false; });
    window.addEventListener('pointermove', e => {
      if (!dragging) return;
      camAngle = clamp(camAngle - (e.clientX - prevX) * 0.006, -0.85, 0.85);
      camHeight = clamp(camHeight - (e.clientY - prevY) * 0.02, 2.4, 12);
      prevX = e.clientX;
      prevY = e.clientY;
    });
    dom.addEventListener('wheel', e => {
      e.preventDefault();
      camRadius = clamp(camRadius + e.deltaY * 0.008, 8, 24);
    }, { passive: false });

    window.addEventListener('resize', () => {
      if (!renderer || !camera) return;
      const nw = container.clientWidth || 900;
      const nh = container.clientHeight || 390;
      camera.aspect = nw / nh;
      fitCameraToAspect(nw / nh);
      renderer.setSize(nw, nh);
    });

    clock = new THREE.Clock();
    animate();
  }

  function fitCameraToAspect(aspect) {
    if (!camera) return;
    if (aspect < 1.05) {           // phones: push in and aim at the desks so the soldiers fill the tall screen
      camRadius = 18.4;
      camHeight = 7.0;
      camera.fov = 44;
      camTarget.y = 2.0;
    } else if (aspect < 1.6) {
      camRadius = 20.0;
      camHeight = 8.2;
      camera.fov = 40;
      camTarget.y = 2.9;
    } else {
      camRadius = 18.4;
      camHeight = 6.9;
      camera.fov = 36;
      camTarget.y = 2.9;
    }
    camera.updateProjectionMatrix();
  }

  function updateCamera() {
    camera.position.set(Math.sin(camAngle) * camRadius, camHeight, Math.cos(camAngle) * camRadius);
    camera.lookAt(camTarget);
  }

  function updateSoldier(rig, dt, t, w, h) {
    const speaking = rig.state === 'speaking';
    const working = rig.state === 'working';
    const target = speaking ? SPEAK_MARK : rig.station.pos;

    const dx = target.x - rig.group.position.x;
    const dz = target.z - rig.group.position.z;
    const dist = Math.sqrt(dx * dx + dz * dz);
    let walking = false;
    if (dist > 0.05) {
      const step = Math.min(dist, 3.6 * dt);
      rig.group.position.x += (dx / dist) * step;
      rig.group.position.z += (dz / dist) * step;
      walking = true;
    }
    rig.group.rotation.y = lerp(rig.group.rotation.y, 0, 0.14);

    // sit down at the desk while working, stand at the same spot otherwise
    const seatedTarget = (working && dist < 0.25) ? 1 : 0;
    rig.seatBlend = lerp(rig.seatBlend || 0, seatedTarget, 0.1);
    const s = rig.seatBlend;
    rig.group.position.y = -0.44 * s;
    const hipRot = -1.42 * s + (walking ? Math.sin(t * 9) * 0.42 * (1 - s) : 0);
    const kneeRot = 1.42 * s + (walking ? Math.max(0, Math.sin(t * 9)) * 0.5 * (1 - s) : 0);
    rig.legs.forEach(l => {
      l.hip.rotation.x = hipRot;
      l.knee.rotation.x = kneeRot;
    });

    const right = rig.rightArm;
    const left = rig.leftArm;
    const approach = 0.16;
    if (rig.state === 'salute') {
      right.shoulder.rotation.x = lerp(right.shoulder.rotation.x, -2.3, 0.2);
      right.shoulder.rotation.z = lerp(right.shoulder.rotation.z, 0.4, 0.2);
      right.elbow.rotation.x = lerp(right.elbow.rotation.x, -1.1, 0.2);
      left.shoulder.rotation.x = lerp(left.shoulder.rotation.x, 0.04, 0.15);
      left.elbow.rotation.x = lerp(left.elbow.rotation.x, -0.1, 0.15);
      rig.head.rotation.x = lerp(rig.head.rotation.x, -0.04, 0.15);
    } else if (speaking) {
      right.shoulder.rotation.x = lerp(right.shoulder.rotation.x, -1.85 + Math.sin(t * 3.4) * 0.12, 0.15);
      right.shoulder.rotation.z = lerp(right.shoulder.rotation.z, -0.18, 0.15);
      right.elbow.rotation.x = lerp(right.elbow.rotation.x, -0.5 + Math.sin(t * 5) * 0.22, 0.2);
      left.shoulder.rotation.x = lerp(left.shoulder.rotation.x, -0.16, 0.15);
      left.elbow.rotation.x = lerp(left.elbow.rotation.x, -0.28, 0.15);
      rig.head.rotation.x = lerp(rig.head.rotation.x, 0.05 + Math.sin(t * 2.6) * 0.05, 0.15);
    } else if (s > 0.5) {
      // seated, typing on the desk
      right.shoulder.rotation.x = lerp(right.shoulder.rotation.x, -0.82 + Math.sin(t * 7.3) * 0.06, 0.2);
      right.shoulder.rotation.z = lerp(right.shoulder.rotation.z, 0, 0.2);
      right.elbow.rotation.x = lerp(right.elbow.rotation.x, -1.05 + Math.sin(t * 9.1) * 0.13, 0.25);
      left.shoulder.rotation.x = lerp(left.shoulder.rotation.x, -0.78 + Math.cos(t * 6.7) * 0.06, 0.2);
      left.elbow.rotation.x = lerp(left.elbow.rotation.x, -1.0 + Math.cos(t * 8.3) * 0.13, 0.25);
      rig.head.rotation.x = lerp(rig.head.rotation.x, 0.16, 0.12);
    } else {
      // standing at ease at the station
      right.shoulder.rotation.x = lerp(right.shoulder.rotation.x, 0.04 + Math.sin(t * 1.5) * 0.02, approach);
      right.shoulder.rotation.z = lerp(right.shoulder.rotation.z, -0.05, approach);
      right.elbow.rotation.x = lerp(right.elbow.rotation.x, -0.12, approach);
      left.shoulder.rotation.x = lerp(left.shoulder.rotation.x, 0.04 - Math.sin(t * 1.5) * 0.02, approach);
      left.elbow.rotation.x = lerp(left.elbow.rotation.x, -0.12, approach);
      rig.head.rotation.x = lerp(rig.head.rotation.x, 0, 0.1);
    }
    rig.rifle.visible = !working && !speaking && rig.state !== 'salute';

    // station ring
    if (rig.ring) {
      const col = rig.state === 'speaking' ? 0xf59e0b : (isPaired(rig.id) ? 0x22d3ee : (working ? accent : 0x64748b));
      rig.ring.material.color.setHex(col);
      const pulse = rig.state === 'speaking' ? 1 + Math.sin(t * 8) * 0.1 : (working ? 1 + Math.sin(t * 3) * 0.05 : 1);
      rig.ring.scale.setScalar(pulse);
      rig.ring.position.y = 0.02 - rig.group.position.y;
    }

    // speaking timer
    if (rig.timer > 0) {
      rig.timer -= dt;
      if (rig.timer <= 0) {
        rig.state = rig.agent.working ? 'working' : 'idle';
        rig.timer = 0;
        if (speechTarget === rig) speechTarget = null;
        updateLabel(rig);
        updateOpsStats();
      }
    }

    // floating name plate: only the soldiers worth reading at a glance
    if (rig.labelEl) {
      const frontRow = rig.station && rig.station.row === rig.station.rows - 1;
      const wanted = rig.state === 'speaking' || isPaired(rig.id) || !!rig.agent.is_leader || frontRow;
      // while someone speaks, the panel owns the stage: every other tag steps back
      const allowed = wanted && (!speechTarget || speechTarget === rig);
      const pos = new THREE.Vector3();
      rig.group.getWorldPosition(pos);
      pos.y += (rig.state === 'speaking' ? 1.55 : 2.2) - rig.group.position.y * 0.5;
      pos.project(camera);
      const inView = pos.z < 1 && pos.z > -1;
      rig.labelEl.style.display = (allowed && inView) ? 'block' : 'none';
      rig.labelPoint = (allowed && inView)
        ? { x: (pos.x * 0.5 + 0.5) * w, y: (-pos.y * 0.5 + 0.5) * h }
        : null;
    }
  }

  function layoutLabels() {
    const items = [];
    soldierRigs.forEach(rig => {
      if (rig.labelEl && rig.labelPoint) items.push(rig);
    });
    if (!items.length) return;
    items.sort((a, b) => a.labelPoint.y - b.labelPoint.y);
    const placed = [];
    items.forEach(rig => {
      const el = rig.labelEl;
      const w = el.offsetWidth || 90;
      const h = el.offsetHeight || 16;
      let x = rig.labelPoint.x;
      let y = rig.labelPoint.y;
      for (let guard = 0; guard < 24; guard++) {
        const clash = placed.find(r => Math.abs(r.x - x) < (r.w + w) / 2 + 6 && Math.abs(r.y - y) < (r.h + h) / 2 + 3);
        if (!clash) break;
        y = clash.y - (h + 5);
        x += (x < clash.x ? -1 : 1) * Math.min(26, w * 0.25);
      }
      placed.push({ x, y, w, h });
      el.style.transform = 'translate(-50%, -100%) translate(' + Math.round(x) + 'px, ' + Math.round(y) + 'px)';
    });
  }

  function animate() {
    requestAnimationFrame(animate);
    if (!renderer || !scene || !camera) return;
    const dt = Math.min(0.05, clock.getDelta());
    const t = clock.getElapsedTime();
    const w = renderer.domElement.clientWidth || 900;
    const h = renderer.domElement.clientHeight || 390;

    updateCamera();

    // monitor flicker + beacons + radar
    monitorScreens.forEach((m, i) => {
      m.material.emissiveIntensity = 0.72 + 0.2 * Math.sin(t * 1.6 + m.phase) + (Math.sin(t * 21 + i) > 0.96 ? 0.2 : 0);
    });
    beacons.forEach(b => {
      b.cone.rotation.y = t * 1.1 + b.phase;
      b.cone.material.opacity = 0.08 + 0.09 * Math.abs(Math.sin(t * 2.2 + b.phase));
      b.dome.material.emissiveIntensity = 0.55 + 0.45 * Math.abs(Math.sin(t * 2.2 + b.phase));
    });
    if (radarDish) radarDish.rotation.y += dt * 1.2;
    if (speakCone) {
      speakCone.visible = !!speechTarget;
      if (speakCone.visible) speakCone.material.opacity = 0.07 + 0.05 * Math.abs(Math.sin(t * 2));
    }

    soldierRigs.forEach(rig => updateSoldier(rig, dt, t, w, h));

    layoutLabels();
    if (pairChips) pairChips.visible = !speechTarget;

    if (pairs.length) {
      const now = Date.now();
      const alive = pairs.filter(p => p.until > now);
      if (alive.length !== pairs.length) {
        pairs = alive;
        rebuildPairBeams();
        soldierRigs.forEach(rig => updateLabel(rig));
      }
      if (pairGroup) {
        const pulse = 0.4 + 0.28 * Math.abs(Math.sin(t * 2.4));
        pairGroup.children.forEach(child => { child.material.opacity = pulse; });
      }
    }
    refreshPairMarkers(t);

    // speech panel follows the soldier who is speaking
    if (speechPanel) {
      if (speechTarget) {
        speechPanel.mesh.visible = true;
        speechPanel.material.opacity = lerp(speechPanel.material.opacity, 1, 0.18);
        const p = speechTarget.group.position;
        speechPanel.mesh.position.set(p.x, 3.5, p.z + 1.35);
        speechPanel.mesh.lookAt(camera.position.x, speechPanel.mesh.position.y, camera.position.z);
      } else if (speechPanel.material.opacity > 0.01) {
        speechPanel.material.opacity = lerp(speechPanel.material.opacity, 0, 0.12);
        if (speechPanel.material.opacity < 0.02) speechPanel.mesh.visible = false;
      }
    }

    renderer.render(scene, camera);
  }

  function debug() {
    const out = [];
    soldierRigs.forEach(rig => out.push({
      id: rig.id, state: rig.state, timer: Math.round(rig.timer * 10) / 10,
      pos: [Math.round(rig.group.position.x * 100) / 100, Math.round(rig.group.position.y * 100) / 100, Math.round(rig.group.position.z * 100) / 100],
      station: [rig.station.pos.x, rig.station.pos.z], seatBlend: Math.round((rig.seatBlend || 0) * 100) / 100
    }));
    return { rigs: out, pairs: pairs.length, speechTarget: speechTarget ? speechTarget.id : null,
             panel: speechPanel ? speechPanel.mesh.position.toArray().map(v => Math.round(v * 100) / 100) : null,
             camera: camera ? camera.position.toArray().map(v => Math.round(v * 100) / 100) : null };
  }

  // Test/preview helper: put whoever is speaking on the mark right away.
  function snapSpeaking() {
    soldierRigs.forEach(rig => {
      if (rig.state === 'speaking') {
        rig.group.position.x = SPEAK_MARK.x;
        rig.group.position.z = SPEAK_MARK.z;
        rig.group.position.y = 0;
        rig.seatBlend = 0;
      }
    });
    return true;
  }

  window.Army3D = {
    init,
    debug,
    snapSpeaking,
    syncSoldiers,
    triggerSalute,
    speak,
    setChannelStats,
    setPairs,
    setOpsStats,
    setCommanderAvatar,
    setHallTheme
  };
})();
