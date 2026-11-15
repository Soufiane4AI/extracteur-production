export default function ({ parentElement, data, setStateValue }) {
  const root = parentElement;
  const svg = root.querySelector('svg');
  const overlay = root.querySelector('.overlay');
  const viewport = root.querySelector('.viewport');
  const help = root.querySelector('.instructions');
  const button = name => root.querySelector(`[data-tool="${name}"]`);
  const copy = value => JSON.parse(JSON.stringify(value));
  const clamp = (value, low = 0, high = 100) => Math.max(low, Math.min(high, value));
  const corners = data.mode === 'corners';
  const viewKey = `document-editor:${data.editor_id}`;
  let view = {};
  try { view = JSON.parse(sessionStorage.getItem(viewKey) || '{}'); } catch (_) { /* vue par défaut */ }
  let regions = copy(data.regions);
  let selected = regions.length ? clamp(Number.isInteger(view.selected) ? view.selected : 0, 0, regions.length-1) : -1;
  let adding = false;
  let drag = null;
  let zoom = clamp(Number.isFinite(view.zoom) ? view.zoom : 1, 1, 3);
  const ns = 'http://www.w3.org/2000/svg';
  const image = svg.querySelector('image');
  image.setAttribute('href', data.image);
  svg.style.aspectRatio = String(data.ratio);
  svg.style.width = `${zoom * 100}%`;
  root.querySelector('.zoom').textContent = `${Math.round(zoom * 100)} %`;
  button('add').hidden = corners;
  button('delete').hidden = corners;

  function node(tag, attrs, text) {
    const item = document.createElementNS(ns, tag);
    for (const [key, value] of Object.entries(attrs)) item.setAttribute(key, value);
    if (text !== undefined) item.textContent = text;
    overlay.appendChild(item);
    return item;
  }

  function handle(x, y, id, label, color) {
    // Poignées de taille visuelle constante, même sur une photo très allongée.
    const bounds = svg.getBoundingClientRect();
    const hx = 650 / Math.max(bounds.width, 100);
    const hy = 650 / Math.max(bounds.height, 100);
    node('rect', { x: x - hx, y: y - hy, width: hx * 2, height: hy * 2,
      fill: 'white', stroke: color, 'stroke-width': 2, 'vector-effect': 'non-scaling-stroke',
      'data-handle': id, class: 'handle', role: 'button', tabindex: 0, 'aria-label': label });
  }

  function draw() {
    try { sessionStorage.setItem(viewKey, JSON.stringify({ selected, zoom })); } catch (_) { /* stockage facultatif */ }
    overlay.replaceChildren();
    if (corners) {
      node('polygon', { points: regions.map(p => p.join(',')).join(' '),
        fill: '#e8751a18', stroke: '#de701b', 'stroke-width': 2, 'vector-effect': 'non-scaling-stroke' });
      regions.forEach(([x, y], i) => {
        handle(x, y, `point-${i}`, `Déplacer le coin ${i + 1}`, '#c76a19');
        node('text', { x: clamp(x + 1, 1, 96), y: clamp(y + 2, 2, 98), fill: '#9e3c00',
          'font-size': 2, 'pointer-events': 'none' }, String(i + 1));
      });
    } else {
      regions.forEach(([l, t, r, b], i) => {
        node('rect', { x: l, y: t, width: r - l, height: b - t,
          fill: i === selected ? '#e34a4230' : '#e34a4215', stroke: '#de3e35',
          'stroke-width': i === selected ? 3 : 2, 'vector-effect': 'non-scaling-stroke',
          'data-zone': i, class: 'zone', role: 'button', tabindex: 0,
          'aria-label': `Déplacer la zone LOCAL ${i + 1}` });
        node('text', { x: l + .5, y: Math.max(2, t - 1), fill: '#ad201a',
          'font-size': 1.7, 'pointer-events': 'none' }, `LOCAL ${i + 1}`);
        if (i === selected) {
          for (const [side, x, y] of [['nw', l, t], ['n', (l+r)/2, t], ['ne', r, t],
              ['e', r, (t+b)/2], ['se', r, b], ['s', (l+r)/2, b], ['sw', l, b], ['w', l, (t+b)/2]]) {
            handle(x, y, `${i}-${side}`, `Redimensionner la zone ${i + 1}, ${side}`, '#de3e35');
          }
        }
      });
    }
    button('delete').disabled = selected < 0;
    button('add').disabled = regions.length >= 8;
    button('add').setAttribute('aria-pressed', String(adding));
    help.textContent = corners
      ? 'Déplacez les quatre poignées orange pour inclure toutes les lignes. Ordre : 1 haut gauche, 2 haut droit, 3 bas droit, 4 bas gauche.'
      : adding ? 'Tracez une nouvelle zone LOCAL sur l’image. Échap pour annuler.'
        : 'Cliquez dans une zone rouge pour la sélectionner. Glissez son intérieur pour la déplacer ou ses poignées pour la redimensionner. Le zoom permet un réglage plus précis.';
  }

  function point(event) {
    const bounds = svg.getBoundingClientRect();
    return [clamp((event.clientX - bounds.left) * 100 / bounds.width),
      clamp((event.clientY - bounds.top) * 100 / bounds.height)];
  }

  function emit() {
    regions = regions.map(row => row.map(value => Math.round(value * 1000) / 1000));
    setStateValue('regions', copy(regions));
  }

  function down(event) {
    if (event.button !== 0 || drag) return;
    const [x, y] = point(event);
    const handleId = event.target.getAttribute('data-handle');
    const zoneId = event.target.getAttribute('data-zone');
    const before = copy(regions);
    if (corners && handleId) {
      const index = Number(handleId.split('-')[1]);
      selected = index;
      drag = { kind: 'point', index, before };
    } else if (!corners && adding && regions.length < 8) {
      selected = regions.length;
      regions.push([x, y, x, y]);
      drag = { kind: 'new', index: selected, start: [x, y], before };
    } else if (!corners && handleId) {
      const [index, side] = handleId.split('-');
      selected = Number(index);
      drag = { kind: 'resize', index: selected, side, before };
    } else if (!corners && zoneId !== null) {
      selected = Number(zoneId);
      drag = { kind: 'move', index: selected, start: [x, y], before };
    } else return;
    svg.setPointerCapture(event.pointerId);
    event.preventDefault();
    draw();
  }

  function move(event) {
    if (!drag) return;
    const [x, y] = point(event);
    const i = drag.index;
    if (drag.kind === 'point') regions[i] = [x, y];
    else if (drag.kind === 'new') {
      regions[i] = [Math.min(x, drag.start[0]), Math.min(y, drag.start[1]), Math.max(x, drag.start[0]), Math.max(y, drag.start[1])];
    } else {
      let [l, t, r, b] = drag.before[i];
      if (drag.kind === 'move') {
        const dx = clamp(x - drag.start[0], -l, 100-r);
        const dy = clamp(y - drag.start[1], -t, 100-b);
        regions[i] = [l+dx, t+dy, r+dx, b+dy];
      } else {
        if (drag.side.includes('w')) l = clamp(x, 0, r-.15);
        if (drag.side.includes('e')) r = clamp(x, l+.15, 100);
        if (drag.side.includes('n')) t = clamp(y, 0, b-.15);
        if (drag.side.includes('s')) b = clamp(y, t+.15, 100);
        regions[i] = [l, t, r, b];
      }
    }
    draw();
  }

  function up(event) {
    if (!drag) return;
    move(event);
    const before = drag.before;
    if (drag.kind === 'new') {
      const [l,t,r,b] = regions[drag.index];
      if (r-l < .3 || b-t < .3) regions = before;
      adding = false;
    }
    drag = null;
    if (svg.hasPointerCapture(event.pointerId)) svg.releasePointerCapture(event.pointerId);
    selected = regions.length ? Math.min(selected, regions.length-1) : -1;
    draw();
    if (JSON.stringify(regions) !== JSON.stringify(before)) emit();
  }

  function cancel() { if (drag) regions = drag.before; drag = null; adding = false; draw(); }
  function zoomTo(value) {
    zoom = clamp(value, 1, 3);
    svg.style.width = `${zoom * 100}%`;
    root.querySelector('.zoom').textContent = `${Math.round(zoom * 100)} %`;
    draw();
  }
  button('add').onclick = () => { adding = !adding; draw(); };
  button('delete').onclick = () => {
    if (!corners && selected >= 0) { regions.splice(selected, 1); selected = regions.length ? 0 : -1; draw(); emit(); }
  };
  button('reset').onclick = () => { regions = copy(data.initial); selected = regions.length ? 0 : -1; adding = false; draw(); emit(); };
  button('in').onclick = () => zoomTo(zoom + .5);
  button('out').onclick = () => zoomTo(zoom - .5);
  svg.addEventListener('pointerdown', down);
  svg.addEventListener('pointermove', move);
  svg.addEventListener('pointerup', up);
  svg.addEventListener('pointercancel', cancel);
  const keyboard = event => {
    if (event.key === 'Escape') cancel();
    if (event.key === 'Delete' && !corners) { event.preventDefault(); button('delete').click(); }
  };
  svg.addEventListener('keydown', keyboard);
  const observer = new ResizeObserver(() => draw());
  observer.observe(viewport);
  draw();
  return () => {
    observer.disconnect();
    svg.removeEventListener('pointerdown', down); svg.removeEventListener('pointermove', move);
    svg.removeEventListener('pointerup', up); svg.removeEventListener('pointercancel', cancel);
    svg.removeEventListener('keydown', keyboard);
  };
}
