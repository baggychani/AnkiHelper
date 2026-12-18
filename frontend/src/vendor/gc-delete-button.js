// Gichan Design System · 삭제 버튼 4 · 마지막 한 올 (gc-delete-button)
// Standalone Web Component. Loading this file never grants it access to application data.
//
// Anki Helper에서 고친 점 (원본 동작은 그대로):
// - label 속성: 버튼 글자를 바꿀 수 있게 (기본 '삭제'). 'unravel'은 글자 두 개짜리라 그대로.
// - --gc-weight · --gc-label-size: 글씨 굵기·크기를 앱에 맞출 수 있게.
// - 화면 읽기 안내에서 초를 빼고, matchMedia가 없는 환경(테스트)에서도 불러올 수 있게.
(() => {
  if (customElements.get('gc-delete-button')) return;
  const mark = `<svg width="1.2em" height="1.2em" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
    <path d="M3 6h18M9 6V4a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1v2M5 6l1 14a1 1 0 0 0 1 1h10a1 1 0 0 0 1-1l1-14M10 10v7m4-7v7"/>
  </svg>`;
  const clamp = (n, min, max) => Math.min(max, Math.max(min, n));
  const media = (query) =>
    typeof window.matchMedia === 'function'
      ? window.matchMedia(query)
      : { matches: false, addEventListener() {}, removeEventListener() {} };
  const reduced = media('(prefers-reduced-motion: reduce)');
  const plain = media('(prefers-reduced-motion: reduce), (forced-colors: active)');

  // All three drawings use the same 8.25em × 2.7em stage. Progress is the only
  // clock, so dragging the timeline and cancelling follow the exact same paths.
  const ramp = (p, a, b) => clamp((p - a) / (b - a), 0, 1);
  const ease = (p, a, b) => {
    const t = ramp(p, a, b);
    return t * t * (3 - 2 * t);
  };
  const move = (node, transform) => node.setAttribute('transform', transform);

  // While holding, the baseline follows elapsed / duration. Only the contour changes shape.
  function waveFront(liquid, progress, time, { amplitude, period }, drain) {
    if (!amplitude || plain.matches || progress === 0 || progress === 1) {
      liquid.style.clipPath = 'inset(0 ' + (1 - progress) * 100 + '% 0 0)';
      return;
    }
    const edge = Math.min(1, progress * 10, (1 - progress) * 10);
    const squeeze = ease(progress, 0.7, 1);
    const height = amplitude * edge * (0.55 + 0.45 * ease(progress, 0, 0.36) - squeeze * 0.28);
    // On release the top initially carries on, then rolls back over the lower edge.
    const tilt = Math.min(14, amplitude * 3) * edge * Math.sin(drain * 2.6 * Math.PI) * (1 - drain);
    const points = ['0 0'];
    for (let i = 0; i <= 40; i++) {
      const y = i / 40;
      const angle = (1.28 * y + 0.35 * (y - 0.5) * squeeze - time / period) * 2 * Math.PI;
      const delta =
        (Math.sin(angle) + 0.15 * Math.sin(angle * 2 + 1)) * height + tilt * Math.cos(Math.PI * y);
      points.push(`calc(${progress * 100}% + ${delta.toFixed(2)}px) ${i * 2.5}%`);
    }
    liquid.style.clipPath = 'polygon(' + points.join(',') + ',0 100%)';
  }

  // A reflected crest moves over the full button. No progress is taken back.
  function reflectWave(liquid, ms, amplitude) {
    const t = ramp(ms, 0, 480);
    if (t === 1) {
      liquid.classList.remove('impact');
      return false;
    }
    const size = Math.min(1.6, amplitude / 4);
    const surge = Math.sin(Math.PI * ramp(t, 0, 0.52));
    const echo = 0.36 * Math.sin(Math.PI * ramp(t, 0.48, 1));
    const surface = ['100% 0'];
    const crest = [];
    const trail = [];
    for (let i = 0; i <= 24; i++) {
      const y = i / 24;
      const bend = Math.cos(Math.PI * (1.55 * y - 1.8 * t));
      const depth = size * (surge * (8 + 5 * bend) + echo * (8 - 5 * bend));
      const travel = size * (1 - (1 - t) ** 2) * (30 + 6 * bend);
      const point = (x) => `calc(100% - ${x.toFixed(2)}px) ${(y * 100).toFixed(2)}%`;
      surface.push(point(depth));
      crest.push(point(travel));
      trail.push(point(travel + size * (3 + 1.6 * bend)));
    }
    liquid.classList.add('impact');
    liquid.style.setProperty('--surface-wave', 'polygon(' + surface.join(',') + ',100% 100%)');
    liquid.style.setProperty('--crest', 'polygon(' + crest.concat(trail.reverse()).join(',') + ')');
    liquid.style.setProperty('--shine', 0.38 * ease(t, 0, 0.12) * (1 - ease(t, 0.12, 1)));
    return true;
  }

  const bin = `<g stroke="currentColor" stroke-width="2.1" fill="none">
    <path d="M-7 -4L-6 8Q-6 9 -5 9H5Q6 9 6 8L7 -4 M-2 -2V5 M2 -2V5"/>
    <path class="lid" d="M-9 -6H9 M-3 -6V-8Q-3 -9 -2 -9H2Q3 -9 3 -8V-6"/>
  </g>`;
  const border = 'M60 1H155Q164 1 164 10V44Q164 53 155 53H10Q1 53 1 44V10Q1 1 10 1Z';

  function unravel(svg, { slack }) {
    svg.innerHTML = `
      <path class="paper" d="${border}"/>
      <path class="stitches" d="${border}" stroke-dasharray="1.5 5" opacity=".27"/>
      <path class="edge" d="${border}" pathLength="1"/>
      <path class="yarn" stroke-width="1.8"/>
      <circle class="knot" r="2.5" fill="var(--ink)"/>
      <text class="letter">삭</text><text class="letter">제</text>
      <g class="bin"><path d="M-7 -5H7L6 9H-6Z" class="paper"/>${bin}</g>`;
    const edge = svg.querySelector('.edge');
    const yarn = svg.querySelector('.yarn');
    const knot = svg.querySelector('.knot');
    const letters = svg.querySelectorAll('text');
    const can = svg.querySelector('.bin');
    const lid = svg.querySelector('.lid');
    const length = edge.getTotalLength();
    return (p) => {
      const unwound = ramp(p, 0.045, 0.78);
      const pull = ease(p, 0, 0.065) * (1 - ease(p, 0.78, 0.84));
      edge.setAttribute('stroke-dasharray', `0 ${unwound} 1 1`);
      edge.style.opacity = unwound === 1 ? '0' : '1';
      const { x, y } = edge.getPointAtLength(length * unwound);
      // Rotate a loose loop from the mouth of the bin to the moving seam.
      const guide = ease(y, 24, 50) * ease(x, 58, 87);
      const ox = 60 + 15 * guide,
        oy = 22 + 19 * guide;
      const dx = x - ox,
        dy = y - oy;
      const d = Math.max(1, Math.hypot(dx, dy));
      const h = Math.min(slack, d * 0.23) * (1 + 0.12 * Math.sin(p * 44));
      const point = (t, height) =>
        `${ox + t * dx - (dy * height) / d} ${oy + t * dy + (dx * height) / d}`;
      move(yarn, `translate(60 22) scale(${pull}) translate(-60 -22)`);
      yarn.setAttribute(
        'd',
        `M60 22 C${60 + 14 * guide} ${22 - 7 * guide} ${60 + 7 * guide} ${22 + 26 * guide} ${ox} ${oy}
        C${point(0.25, -h * 1.4)} ${point(0.7, -h)} ${point(0.54, h * 0.4)}
        C${point(0.42, h * 1.5)} ${point(0.28, -h * 0.6)} ${point(0.65, 0)} Q${point(0.88, h * 0.68)} ${x} ${y}`,
      );
      move(knot, `translate(${x} ${y}) scale(${pull})`);
      letters.forEach((letter, i) => {
        const t = ease(p, 0.74 + i * 0.075, 0.89 + i * 0.065);
        const lift = Math.sin(t * Math.PI);
        const gap = 26 + 8 * ease(p, 0, 0.14) + 19 * i;
        move(
          letter,
          `translate(${60 + gap * (1 - t)} ${27 - 5 * t - 14 * lift})
          rotate(${-55 * lift}) scale(${1 - t})`,
        );
      });
      const shut = ease(p, 0.948, 1);
      const open = ease(p, 0, 0.085) * (1 - shut);
      move(lid, `rotate(${-55 * open} -8 -6)`);
      move(can, `translate(${60 + 22.5 * ease(p, 0.9, 1)} ${27 + 2 * open}) scale(${1 + open * 0.12})`);
    };
  }

  function shred(svg, { strips }) {
    // Each ribbon clips a copy of the original artwork, including its lettering.
    const width = 165 / strips;
    svg.innerHTML = `
      <defs>
        <g id="sheet">
          <rect width="165" height="54" rx="9" class="sheet"/>
          <g transform="translate(60 27)">${bin}</g>
          <text x="98" y="27" font-size="20" text-anchor="middle" dominant-baseline="central" fill="white">삭제</text>
        </g>
        <clipPath id="intact"><rect width="165" height="54"/></clipPath>
        <linearGradient id="fold" x2=".12" y2="1">
          <stop stop-opacity=".42"/><stop offset=".27" stop-opacity=".04"/>
          <stop offset=".56" stop-color="white" stop-opacity=".28"/>
          <stop offset=".84" stop-opacity=".04"/><stop offset="1" stop-opacity=".23"/>
        </linearGradient>
        <linearGradient id="reverse" x2="0" y2="1">
          <stop stop-color="var(--ink)"/>
          <stop offset="1" stop-color="var(--paper)"/>
        </linearGradient>
      </defs>
      <path class="stitches" d="${border}" opacity=".27" stroke-dasharray="2 5"/>
      <g class="ribbons">${Array.from(
        { length: strips },
        (_, i) => `
        <g>
          <clipPath id="strip-${i}"><path/></clipPath>
          <path fill="black" opacity=".13" transform="translate(1 1.4)"/>
          <g clip-path="url(#strip-${i})">
            <use href="#sheet"/><path fill="url(#fold)"/>
            <path fill="url(#reverse)" opacity=".8"/>
          </g>
        </g>`,
      ).join('')}
      </g>
      <use href="#sheet" clip-path="url(#intact)"/>
      <g class="cutter">
        <rect x="-4" y="-2.5" width="173" height="5" rx="2.5"/>
        <path d="M0 -1H165" stroke="white" opacity=".38"/>
      </g>
      <path class="tick" d="M-9 0L-3 6L9 -7" stroke-width="3"/>`;
    const paper = svg.querySelector('#intact rect');
    const cutter = svg.querySelector('.cutter');
    const tick = svg.querySelector('.tick');
    const stripsGroup = svg.querySelector('.ribbons');
    const ribbons = Array.from(stripsGroup.children, (node, i) => ({
      node,
      paths: [...node.querySelectorAll('path')],
      x: (i + 0.5) * width,
    }));
    // Sample once per take. Scrubbing and lifting the pointer retrace the same paths.
    let previous;
    const prepare = (variation) => {
      const phase = variation * 2 * Math.PI;
      const order = variation < 0.5 ? 0.382 : 0.618;
      ribbons.forEach((ribbon, i) => {
        // Space releases across the cut instead of sweeping left to right.
        const slot = (i * order + variation) % 1;
        ribbon.bend = Math.sin(i * 1.92 + 1 + phase);
        ribbon.drift = Math.cos(i * 3.65 + 0.8 - phase);
        ribbon.spin = Math.sin(i * 4.18 + phase * 3);
        ribbon.sway = Math.cos(i * 2.03 - phase * 2);
        ribbon.start = 0.59 + 0.2 * slot + 0.012 * ribbon.spin;
        ribbon.end = Math.min(1, ribbon.start + 0.265 + 0.06 * ribbon.sway);
      });
      previous = variation;
    };
    return (p, _, variation) => {
      if (variation !== previous) prepare(variation);
      const y = 54 * (1 - ramp(p, 0.06, 0.6));
      const curl = ease(p, 0.055, 0.55);
      const blade = ease(p, 0, 0.06) * (1 - ease(p, 0.76, 0.82));
      paper.setAttribute('height', y);
      cutter.style.display = blade ? '' : 'none';
      move(cutter, `translate(82.5 ${y}) scale(${blade}) translate(-82.5 0)`);
      move(tick, `translate(82.5 27) scale(${Number(p === 1)})`);
      stripsGroup.style.display = p > 0.06 && p < 1 ? '' : 'none';
      if (p <= 0.06 || p === 1) return;
      ribbons.forEach(
        ({
          node,
          paths: [clip, shadow, light, back],
          x,
          bend,
          drift,
          spin,
          sway,
          start,
          end: finish,
        }) => {
          const fall = ramp(p, start, finish);
          const w = width / 2 - ease(p, 0.055, 0.33) * 1.1;
          const offset = curl * (7 + 4 * drift);
          // Keep the uncut end at the blade while the lower end hangs loose.
          const extension = Math.max(0, offset - y);
          const top = Math.max(0, y - offset);
          const roll = fall * Math.PI * (0.84 + 0.61 * spin);
          const flutter = Math.sin(roll + bend * 2 + p * 6);
          const bow = curl * (2.4 * bend + 2.7 * (x / 82.5 - 1) + 1.7 * flutter);
          const tip = 54 + curl * (4 * drift - 5);
          const mid = top + (tip - top) * 0.63;
          const end = x + bow;
          const lip = curl * (2.7 + 2.3 * flutter);
          const tilt = bend * 2 * curl;
          const edge = `Q${end} ${tip + lip} ${end + w} ${tip + tilt}`;
          const d = `M${x - w} ${top} C${x - w} ${mid} ${end - w - bow * 1.5} ${mid} ${end - w} ${tip}
          ${edge} C${end + w - bow * 1.5} ${mid} ${x + w} ${mid} ${x + w} ${top}Z`;
          clip.setAttribute('d', d);
          light.setAttribute('d', d);
          shadow.setAttribute('d', d);
          back.setAttribute('d', `M${end - w} ${tip} ${edge} Q${end} ${tip - lip} ${end - w} ${tip}Z`);
          // Each strip tumbles about its long axis while gravity accelerates the fall.
          const face = Math.cos(roll);
          const dx = fall * (bend * 17 + 6 * flutter) + 6 * sway * Math.sin(Math.PI * fall);
          const dy = offset - extension / 2 + (11 + 4 * drift) * fall + (30 + 3 * bend) * fall ** 2;
          const pitch =
            1 +
            extension / 54 -
            (0.3 + 0.17 * sway) * Math.sin(fall * Math.PI * (0.91 + 0.26 * spin)) ** 2;
          move(
            node,
            `translate(${x + dx} ${27 + dy}) rotate(${fall * (54 * drift + 11 * flutter)})
          scale(${face} ${pitch}) translate(${-x} -27)`,
          );
          node.style.opacity = 1 - ease(fall, 0.46 + 0.08 * spin, 0.88);
        },
      );
    };
  }

  function lastThread(svg, { strands, duration, tint }) {
    const middle = (strands - 1) / 2;
    const frayMs = Math.min(1500, duration * 0.36);
    svg.innerHTML = `
      <g class="halves">
        <path/><path/>
        <g class="icon">${bin}</g><text>삭제</text>
      </g>
      <g class="join"><path d="M71 2V52" stroke-width="3" stroke="var(--tint)"/>
        <path class="seam" d="M71 3V51" stroke-dasharray="2 4"/></g>
      <g class="threads">${Array.from(
        { length: strands },
        () => '<g><path/><circle r="1.65"/><circle r="1.65"/></g>',
      ).join('')}
      </g>
      <path class="snap" d="M67 17L64 11M74 17L78 10M67 37L64 43M74 37L78 44"/>`;
    const [left, right] = svg.querySelectorAll('.halves > path');
    const icon = svg.querySelector('.icon');
    const label = svg.querySelector('text');
    const seam = svg.querySelector('.join');
    const snap = svg.querySelector('.snap');
    const threads = Array.from(svg.querySelector('.threads').children, (node, i) => {
      // Alternate top and bottom. Extra hold time belongs to the final strand.
      const order = i < middle ? i * 2 : (strands - 1 - i) * 2 + 1;
      const u = order / (strands - 2);
      const y = 8 + (38 * i) / (strands - 1);
      return {
        node,
        path: node.children[0],
        a: node.children[1],
        b: node.children[2],
        y,
        center: i === middle,
        sign: i % 2 ? -1 : 1,
        breakAt: i === middle ? duration : frayMs * (0.16 + 0.36 * u + 0.48 * u * u),
        // The anchor follows the curved face of its half as the fabric stretches.
        weight: ease(1 - Math.abs(y - 27) / 21, 0, 1),
      };
    });
    const spring = (ms, period, decay) =>
      Math.sin((2 * Math.PI * ms) / period) * Math.exp(-ms / decay) * (1 - ease(ms, 450, 600));

    return (p, after) => {
      const elapsed = p * duration;
      const fray = ramp(elapsed, 0, frayMs);
      const hold = ramp(elapsed, frayMs, duration);
      const open = ease(fray, 0, 0.21);
      const taut = ease(hold, 0.055, 0.4);
      // At the limit the thread hardly lengthens. The sides yield under each
      // pull, ease back, then brace harder for the next one.
      const first = ease(hold, 0.36, 0.48);
      const second = ease(hold, 0.56, 0.7);
      const final = ease(hold, 0.76, 0.94);
      const effort =
        0.68 * (first - ease(hold, 0.48, 0.56)) + 0.86 * (second - ease(hold, 0.7, 0.78)) + final;
      const release = ease(after, 0, 145);
      const kick = 23 * spring(after, 245, 150);
      const strain = effort * (0.7 * Math.sin(elapsed / 17) + 0.25 * Math.sin(elapsed / 9));
      const flex = (3.6 * effort + strain) * (1 - release);
      const reach = ease(hold, 0, 0.39);
      if (tint) {
        const warmth =
          (0.1 * fray ** 2 + 0.17 * reach + 0.16 * first + 0.23 * second + 0.34 * final) *
          (1 - ease(after, 40, 490));
        svg.style.setProperty('--red', (6 + 21 * warmth).toFixed(2) + '%');
        svg.style.setProperty('--contrast', (15 * warmth).toFixed(2) + '%');
      }
      // The last strand draws the two inner edges into points. On release the pieces
      // fly apart, regain their width and overshoot their resting positions.
      const load = 7 * open + 8 * ease(fray, 0.12, 1) + 25 * reach;
      const pull = load * (1 - release) + 26 * release + kick + flex;
      const spread =
        (4 * ease(fray, 0, 1) + 11 * reach) * (1 - release) + 6 * release + kick + 1.45 * flex;
      const pinch = (6 + 0.8 * flex) * taut * (1 - ease(after, 0, 65)) - 3 * spring(after, 180, 95);
      const l = 71 - pull,
        r = 71 + pull;
      const cut = 5 * open;
      left.setAttribute(
        'd',
        `M${l - cut} 1H${10 - spread}q-9 0 -9 9v34q0 9 9 9H${l - cut}
        q${cut} 0 ${cut} ${-cut}V48c0 -7 ${pinch} -14 ${pinch} -21s${-pinch} -14 ${-pinch} -21
        V${1 + cut}q0 ${-cut} ${-cut} ${-cut}Z`,
      );
      right.setAttribute(
        'd',
        `M${r + cut} 1H${155 + spread}q9 0 9 9v34q0 9 -9 9H${r + cut}
        q${-cut} 0 ${-cut} ${-cut}V48c0 -7 ${-pinch} -14 ${-pinch} -21s${pinch} -14 ${pinch} -21
        V${1 + cut}q0 ${-cut} ${cut} ${-cut}Z`,
      );
      move(
        icon,
        `translate(${(1 - spread + l + pinch) / 2 + 7 * (1 - open)} 27) rotate(${-kick * 0.65 + flex})`,
      );
      move(
        label,
        `translate(${(164 + spread + r - pinch) / 2 - 7 * (1 - open)} 27) rotate(${kick * 0.43 - flex * 0.65})`,
      );
      seam.style.opacity = 1 - ease(fray, 0, 0.07);
      snap.style.opacity = p === 1 ? 1 - ease(after, 70, 310) : 0;
      move(snap, `translate(71 27) scale(${0.3 + 1.1 * ease(after, 0, 137)}) translate(-71 -27)`);
      threads.forEach(({ node, path, a, b, y, sign, center, breakAt, weight }) => {
        const x = l - 4 + pinch * weight,
          z = 142 - x;
        const ms = elapsed - breakAt + after;
        const broken = ms >= 0;
        if (!broken) {
          // A slack loop straightens and thins as the last strand bears the load.
          const bend = center
            ? open * (4 + 10 * ease(hold, 0, 0.09)) * (1 - taut) + 1.7 * strain
            : sign * 6 * open * (1 - ease(elapsed, 0, breakAt));
          path.setAttribute('d', `M${x} ${y}Q71 ${y + bend} ${z} ${y}`);
        } else {
          const retract = ease(ms, 0, center ? 80 : 65);
          const tail = (69 - x) * (1 - retract) + (center ? 11 : 7) * retract;
          const whip = sign * ((center ? 17 : 7) * spring(ms, 153, 105) + 4 * retract);
          path.setAttribute(
            'd',
            `M${x} ${y}q${tail * 0.55} ${-whip} ${tail} ${whip}
            M${z} ${y}q${-tail * 0.55} ${whip} ${-tail} ${-whip}`,
          );
        }
        if (center)
          path.style.strokeWidth =
            1.6 + 1.1 * ease(fray, 0.64, 1) - 1.25 * taut - 0.06 * flex + 0.6 * release;
        move(a, `translate(${x} ${y})`);
        move(b, `translate(${z} ${y})`);
        node.style.opacity = open * (1 - (center ? 0.18 : 0.55) * ease(ms, 0, 110));
      });
      return p === 1 && after < 600;
    };
  }

  class DeleteButton extends HTMLElement {
    static observedAttributes = [
      'disabled',
      'duration',
      'amplitude',
      'period',
      'cancel',
      'motion-only',
      'variant',
      'slack',
      'strips',
      'strands',
      'tint',
      'label',
    ];
    #key = null;
    #frame = 0;
    #settle = 0;
    #value = 0;
    #variation = 0;
    #start = 0;
    #button;
    #liquid;
    #output;
    #options;
    #life;
    #art;
    #draw;

    constructor() {
      super();
      const root = this.attachShadow({ mode: 'open' });
      const label = `<span>${mark}<b>삭제</b></span>`;
      root.innerHTML = `<style>
        :host { display:inline-block; font:inherit; vertical-align:middle; }
        button {
          background:var(--gc-surface,white); color:var(--gc-danger,#ba1424);
          border:var(--gc-edge,1.5px) solid var(--gc-fill,#ed3645); border-radius:var(--gc-radius,9px);
          cursor:pointer; display:grid; position:relative; overflow:hidden; width:100%; height:100%;
          padding:0; min-height:2.7em; min-width:6em; font:inherit; font-weight:var(--gc-weight,750);
          user-select:none; -webkit-user-select:none; -webkit-touch-callout:none; touch-action:none;
          -webkit-tap-highlight-color:transparent;
        }
        button:focus-visible {outline:3px solid var(--gc-focus,#305bff);outline-offset:5px}
        button:disabled {opacity:.5;cursor:default}
        span,div {display:flex;align-items:center;justify-content:center;gap:.35em;pointer-events:none;}
        b {font-weight:inherit}
        div {position:absolute;inset:-1px;background:var(--gc-fill,#ed3645);color:white;clip-path:inset(0 100% 0 0)}
        div.impact::before,div.impact::after {content:"";position:absolute;inset:0;background:white}
        div.impact::before {clip-path:var(--surface-wave);opacity:.58}
        div.impact::after {clip-path:var(--crest);opacity:var(--shine)}
        output {position:absolute;clip-path:inset(50%);width:1px;height:1px;overflow:hidden}
        :host([motion-only]) button {border-color:var(--gc-accent,#214bff);color:var(--gc-accent,#214bff)}
        :host([motion-only]) div {background:var(--gc-accent,#214bff)}
        :host([motion-only]) span {display:none}
        :host(:not([motion-only])) {width:8.25em; height:2.7em}
        button.drawn {overflow:visible; border:0; background:transparent}
        button.drawn > span, button.drawn > div {display:none}
        .art {
          --ink:var(--gc-fill,#ed3645);
          --paper:var(--gc-surface,white);
          --tint:color-mix(in srgb, var(--ink) var(--red,6%), var(--paper));
          display:none; position:absolute; inset:0; width:100%; height:100%;
          pointer-events:none; overflow:visible; stroke-linecap:round; stroke-linejoin:round;
        }
        .drawn .art {display:block}
        .art text {font-family:inherit; font-size:var(--gc-label-size,20px); font-weight:var(--gc-weight,750);
          text-anchor:middle; dominant-baseline:central; fill:currentColor}
        .letter {paint-order:stroke; stroke:var(--paper); stroke-width:4}
        .edge,.yarn,.stitches,.tick,.snap,.threads path,.seam {
          fill:none; stroke:var(--ink); stroke-width:1.8;
        }
        .tick {stroke-width:3}
        .paper {fill:var(--paper)}
        #sheet {color:white}
        .sheet {fill:color-mix(in srgb, var(--ink) 86%, black)}
        .cutter {fill:var(--gc-text,#212332)}
        .halves {color:color-mix(in srgb, var(--gc-text,#10121a) var(--contrast,0%), currentColor)}
        .halves > path {fill:var(--tint); stroke:var(--ink); stroke-width:1.6}
        .threads circle {fill:currentColor}
        .threads path {stroke-width:1.6}
        @media(forced-colors:active){div{forced-color-adjust:none;background:Highlight;color:HighlightText}}
      </style><button type="button" aria-describedby="help">${label}<div aria-hidden="true">${label}</div>
        <svg class="art" aria-hidden="true" viewBox="0 0 165 54" preserveAspectRatio="none"></svg></button>
      <output id="help"></output>`;
      const b = (this.#button = root.querySelector('button'));
      this.#liquid = root.querySelector('div');
      this.#art = root.querySelector('.art');
      this.#output = root.querySelector('output');
      b.oncontextmenu = (e) => e.preventDefault();
      b.onpointerdown = (e) => {
        if (!e.isPrimary || e.button !== 0 || this.#key !== null) return;
        b.setPointerCapture(e.pointerId);
        this.#begin(e.pointerId);
      };
      b.onpointermove = (e) => {
        if (this.#key !== e.pointerId) return;
        const r = b.getBoundingClientRect();
        if (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom)
          this.#cancel();
      };
      b.onpointerup =
        b.onpointercancel =
        b.onlostpointercapture =
          (e) => {
            if (e.pointerId === this.#key) this.#cancel();
          };
      b.onkeydown = (e) => {
        if (e.key !== ' ' && e.key !== 'Enter') return;
        e.preventDefault();
        if (!e.repeat && this.#key === null) this.#begin(e.key);
      };
      b.onkeyup = (e) => {
        if (this.#key === e.key) this.#cancel();
      };
      b.onblur = () => this.#cancel();
    }

    connectedCallback() {
      this.attributeChangedCallback();
      const { signal } = (this.#life = new AbortController());
      plain.addEventListener('change', () => this.attributeChangedCallback(), { signal });
      window.addEventListener('blur', () => this.#cancel(), { signal });
      window.addEventListener(
        'keydown',
        (e) => {
          if (e.key === 'Escape') this.#cancel();
        },
        { signal },
      );
      document.addEventListener(
        'visibilitychange',
        () => {
          if (document.hidden) this.#cancel();
        },
        { signal },
      );
    }

    disconnectedCallback() {
      this.#life?.abort();
      this.reset();
    }

    attributeChangedCallback() {
      if (!this.isConnected) return;
      const read = (key, fallback, low, high) => {
        const raw = this.getAttribute(key);
        return raw?.trim() && Number.isFinite(+raw) ? clamp(+raw, low, high) : fallback;
      };
      const variant = this.hasAttribute('motion-only') ? null : this.getAttribute('variant');
      this.#options = {
        duration:
          variant === 'last-thread'
            ? read('duration', 4500, 3000, 6000)
            : read('duration', 1500, 500, 3000),
        amplitude: read('amplitude', 4, 0, 16),
        period: read('period', 650, 200, 1600),
        slack: read('slack', 10, 0, 16),
        strips: Math.round(read('strips', 14, 6, 22)),
        strands: 2 * Math.floor(read('strands', 5, 3, 9) / 2) + 1,
        tint: this.getAttribute('tint') !== 'off',
      };
      this.#art.style.removeProperty('--red');
      this.#art.style.removeProperty('--contrast');
      const draw =
        variant === 'unravel'
          ? unravel
          : variant === 'shred'
            ? shred
            : variant === 'last-thread'
              ? lastThread
              : null;
      const custom = !!draw && !plain.matches;
      this.#button.classList.toggle('drawn', custom);
      this.#draw = custom ? draw(this.#art, this.#options) : null;
      const text = this.getAttribute('label') || '삭제';
      this.shadowRoot.querySelectorAll('b').forEach((node) => (node.textContent = text));
      if (variant !== 'unravel')
        this.#art.querySelectorAll('text').forEach((node) => (node.textContent = text));
      this.#button.disabled = this.hasAttribute('disabled');
      this.#button.setAttribute('aria-label', this.hasAttribute('motion-only') ? '물결 채우기' : text);
      this.reset();
    }

    reset() {
      cancelAnimationFrame(this.#frame);
      this.#key = null;
      this.preview(0);
      this.#output.value = '길게 눌러 실행합니다. Esc로 취소할 수 있습니다.';
    }

    // Preview only paints. Neither playback nor seeking can fire gc-confirm.
    preview(
      progress,
      elapsed = progress * this.#options.duration,
      variation = this.#variation,
      release,
    ) {
      if (this.#key !== null) return;
      cancelAnimationFrame(this.#frame);
      this.#variation = variation;
      this.#paint(clamp(progress, 0, 1), elapsed, release);
    }

    #paint(value, time, release) {
      // In A/B playback a shorter button can be asked to show 100% for many frames.
      // Let the motion settle once, independently of the hold and confirmation clocks.
      if (value === 1 && this.#value === 1) return;
      cancelAnimationFrame(this.#settle);
      if (this.#value === 1) this.#liquid.classList.remove('impact');
      this.#value = value;
      if (this.#draw) {
        if (this.#draw(value, 0, this.#variation)) this.#finishMotion((ms) => this.#draw(1, ms));
        return;
      }
      waveFront(this.#liquid, value, release?.phase ?? time, this.#options, release?.drain ?? 0);
      if (value === 1 && !plain.matches && this.#options.amplitude > 0) {
        this.#finishMotion((ms) => reflectWave(this.#liquid, ms, this.#options.amplitude));
      }
    }

    #finishMotion(draw) {
      const start = performance.now();
      const settle = (now) => {
        if (draw(Math.max(0, now - start))) this.#settle = requestAnimationFrame(settle);
      };
      this.#settle = requestAnimationFrame(settle);
    }

    #emit(name, release) {
      const detail = { progress: this.#value };
      if (release) detail.release = release;
      if (name === 'gc-start' && this.getAttribute('variant') === 'shred')
        detail.variation = this.#variation;
      this.dispatchEvent(new CustomEvent(name, { bubbles: true, detail }));
    }

    #begin(key) {
      if (this.#button.disabled) return;
      cancelAnimationFrame(this.#frame);
      this.#key = key;
      this.#start = performance.now();
      if (this.getAttribute('variant') === 'shred') this.#variation = Math.random();
      this.#output.value = '';
      this.#paint(0, 0);
      this.#emit('gc-start');
      const tick = (now) => {
        if (this.#key !== key || !this.isConnected) return;
        const elapsed = Math.max(0, now - this.#start);
        this.#paint(Math.min(1, elapsed / this.#options.duration), elapsed);
        this.#emit('gc-progress');
        if (this.#key !== key) return;
        if (this.#value < 1) {
          this.#frame = requestAnimationFrame(tick);
        } else {
          this.#key = null;
          this.#output.value = '길게 누르기 완료';
          this.#emit('gc-confirm');
        }
      };
      this.#frame = requestAnimationFrame(tick);
    }

    #cancel() {
      if (this.#key === null) return;
      cancelAnimationFrame(this.#frame);
      this.#key = null;
      this.#output.value = '취소되었습니다.';
      const from = this.#value;
      const start = performance.now();
      const instant = reduced.matches || this.getAttribute('cancel') === 'instant';
      const slosh = !this.#draw && !plain.matches && this.#options.amplitude > 0;
      const duration = instant ? 0 : this.#draw ? 420 : slosh ? 440 : 220;
      const drain = (now) => {
        const t = duration ? clamp((now - start) / duration, 0, 1) : 1;
        // The surface rolls forward briefly before the liquid starts to drain.
        // Share its clock so the other A/B sample can show the same release.
        const release = slosh
          ? { phase: from * this.#options.duration + duration * t * (1 - 2 * t), drain: t }
          : undefined;
        const remaining = this.#draw || slosh ? 1 - ease(t, slosh ? 0.06 : 0, 1) : (1 - t) ** 2;
        this.#paint(from * remaining, now - this.#start, release);
        this.#emit('gc-progress', release);
        if (t < 1) this.#frame = requestAnimationFrame(drain);
        else this.#emit('gc-cancel');
      };
      drain(start);
    }
  }
  customElements.define('gc-delete-button', DeleteButton);
})();
