(function (global) {
  'use strict';

  function hashString(str) {
    let h = 2166136261;
    for (let i = 0; i < str.length; i++) {
      h ^= str.charCodeAt(i);
      h = Math.imul(h, 16777619);
    }
    return (h >>> 0) / 4294967295;
  }

  const NODE_COLORS = {
    dark: {
      database_table: '#60a5fa',
      prism_database: '#a78bfa',
      prism_technology: '#34d399',
      instance: '#fbbf24',
      schema: '#f59e0b',
      unresolved: '#64748b',
      edge: 'rgba(148, 163, 184, 0.28)',
      edgeFk: 'rgba(96, 165, 250, 0.45)',
      edgeImplicit: 'rgba(251, 191, 36, 0.55)',
      edgePrism: 'rgba(167, 139, 250, 0.48)',
      edgeActive: '#93c5fd',
      text: '#e5e7eb',
      textMuted: '#94a3b8',
      ring: '#ffffff',
    },
    light: {
      database_table: '#2563eb',
      prism_database: '#7c3aed',
      prism_technology: '#059669',
      instance: '#d97706',
      schema: '#b45309',
      unresolved: '#94a3b8',
      edge: 'rgba(100, 116, 139, 0.26)',
      edgeFk: 'rgba(37, 99, 235, 0.42)',
      edgeImplicit: 'rgba(217, 119, 6, 0.52)',
      edgePrism: 'rgba(124, 58, 237, 0.44)',
      edgeActive: '#1d4ed8',
      text: '#0f172a',
      textMuted: '#64748b',
      ring: '#0f172a',
    },
  };

  class IridesGraphEngine {
    constructor(canvas, callbacks = {}) {
      this.canvas = canvas;
      this.ctx = canvas.getContext('2d');
      this.onSelectNode = callbacks.onSelectNode || (() => {});
      this.onOpenNode = callbacks.onOpenNode || (() => {});
      this.onHoverNode = callbacks.onHoverNode || (() => {});

      this.theme = 'dark';
      this.nodes = [];
      this.edges = [];
      this.nodeMap = new Map();
      this.adj = new Map();

      this.showLabels = true;
      this.highlightQuery = '';
      this.selectedId = null;
      this.hoveredId = null;

      // Camera state (world -> screen: sx = wx * scale + tx)
      this.tx = 0;
      this.ty = 0;
      this.scale = 1;
      this.width = 800;
      this.height = 600;
      this.dpr = global.devicePixelRatio || 1;

      // Physics state
      this.alpha = 1.0;
      this.rafId = null;
      this.dragNode = null;
      this.isPanning = false;
      this.pointerDownPos = null;
      this.didDrag = false;
      this.lastPointer = null;

      this._bindEvents();
      this._resize();
      this._startLoop();
    }

    _bindEvents() {
      this._onResize = () => this._resize();
      this._ro = new ResizeObserver(this._onResize);
      if (this.canvas.parentElement) {
        this._ro.observe(this.canvas.parentElement);
      }
      global.addEventListener('resize', this._onResize);

      this._onMouseDown = (e) => {
        const rect = this.canvas.getBoundingClientRect();
        const sx = e.clientX - rect.left;
        const sy = e.clientY - rect.top;
        this.pointerDownPos = { x: sx, y: sy };
        this.lastPointer = { x: sx, y: sy };
        this.didDrag = false;

        const hit = this._hitTest(sx, sy);
        if (hit) {
          this.dragNode = hit;
          this.dragNode.fx = hit.x;
          this.dragNode.fy = hit.y;
          this.alpha = Math.max(this.alpha, 0.35);
          this.canvas.style.cursor = 'grabbing';
        } else {
          this.isPanning = true;
          this.canvas.style.cursor = 'grabbing';
        }
      };

      this._onMouseMove = (e) => {
        const rect = this.canvas.getBoundingClientRect();
        const sx = e.clientX - rect.left;
        const sy = e.clientY - rect.top;

        if (this.dragNode) {
          const dx = sx - this.pointerDownPos.x;
          const dy = sy - this.pointerDownPos.y;
          if (Math.hypot(dx, dy) > 3) this.didDrag = true;
          const world = this._screenToWorld(sx, sy);
          this.dragNode.x = world.x;
          this.dragNode.y = world.y;
          this.dragNode.fx = world.x;
          this.dragNode.fy = world.y;
          this.alpha = Math.max(this.alpha, 0.25);
          return;
        }

        if (this.isPanning && this.lastPointer) {
          const dx = sx - this.lastPointer.x;
          const dy = sy - this.lastPointer.y;
          if (Math.hypot(sx - this.pointerDownPos.x, sy - this.pointerDownPos.y) > 3) {
            this.didDrag = true;
          }
          this.tx += dx;
          this.ty += dy;
          this.lastPointer = { x: sx, y: sy };
          return;
        }

        const hit = this._hitTest(sx, sy);
        const nextHover = hit ? hit.id : null;
        if (nextHover !== this.hoveredId) {
          this.hoveredId = nextHover;
          this.canvas.style.cursor = hit ? 'pointer' : 'grab';
          this.onHoverNode(hit || null);
        }
      };

      this._onMouseUp = (e) => {
        const rect = this.canvas.getBoundingClientRect();
        const sx = e.clientX - rect.left;
        const sy = e.clientY - rect.top;

        if (this.dragNode) {
          this.dragNode.fx = null;
          this.dragNode.fy = null;
          if (!this.didDrag) {
            this.selectedId = this.dragNode.id;
            this.onSelectNode(this.dragNode);
          }
          this.dragNode = null;
        } else if (this.isPanning) {
          if (!this.didDrag) {
            const hit = this._hitTest(sx, sy);
            this.selectedId = hit ? hit.id : null;
            this.onSelectNode(hit || null);
          }
          this.isPanning = false;
        }
        this.canvas.style.cursor = this.hoveredId ? 'pointer' : 'grab';
      };

      this._onDblClick = (e) => {
        const rect = this.canvas.getBoundingClientRect();
        const hit = this._hitTest(e.clientX - rect.left, e.clientY - rect.top);
        if (hit) {
          this.onOpenNode(hit);
        }
      };

      this._onWheel = (e) => {
        e.preventDefault();
        const rect = this.canvas.getBoundingClientRect();
        const sx = e.clientX - rect.left;
        const sy = e.clientY - rect.top;
        const factor = e.deltaY < 0 ? 1.12 : 0.89;
        this._zoomAt(sx, sy, factor);
      };

      this._onMouseLeave = () => {
        if (this.dragNode) {
          this.dragNode.fx = null;
          this.dragNode.fy = null;
          this.dragNode = null;
        }
        this.isPanning = false;
        this.hoveredId = null;
        this.onHoverNode(null);
      };

      this.canvas.addEventListener('mousedown', this._onMouseDown);
      global.addEventListener('mousemove', this._onMouseMove);
      global.addEventListener('mouseup', this._onMouseUp);
      this.canvas.addEventListener('dblclick', this._onDblClick);
      this.canvas.addEventListener('wheel', this._onWheel, { passive: false });
      this.canvas.addEventListener('mouseleave', this._onMouseLeave);
    }

    _resize() {
      const parent = this.canvas.parentElement;
      const w = parent ? parent.clientWidth : 800;
      const h = parent ? parent.clientHeight : 600;
      if (!w || !h) return;
      const prevW = this.width;
      const prevH = this.height;
      this.width = w;
      this.height = h;
      this.dpr = global.devicePixelRatio || 1;
      this.canvas.width = Math.floor(w * this.dpr);
      this.canvas.height = Math.floor(h * this.dpr);
      this.canvas.style.width = `${w}px`;
      this.canvas.style.height = `${h}px`;
      if (this.tx === 0 && this.ty === 0) {
        this.tx = w / 2;
        this.ty = h / 2;
      } else {
        this.tx += (w - prevW) / 2;
        this.ty += (h - prevH) / 2;
      }
    }

    setTheme(theme) {
      this.theme = theme === 'light' ? 'light' : 'dark';
    }

    setOptions(opts = {}) {
      if (opts.showLabels !== undefined) this.showLabels = Boolean(opts.showLabels);
      if (opts.highlightQuery !== undefined) this.highlightQuery = String(opts.highlightQuery || '').trim().toLowerCase();
      if (opts.selectedId !== undefined) this.selectedId = opts.selectedId;
    }

    setData(rawNodes, rawEdges) {
      const prevPos = new Map();
      for (const n of this.nodes) prevPos.set(n.id, { x: n.x, y: n.y });

      const count = Math.max(1, rawNodes.length);
      const baseRadius = Math.min(340, 80 + count * 9);

      this.nodes = rawNodes.map((n, idx) => {
        const old = prevPos.get(n.id);
        const angle = (idx / count) * Math.PI * 2 + hashString(n.id) * 0.4;
        const kindOffset = n.kind === 'prism_database' || n.kind === 'prism_technology' ? 0.72 : 1.0;
        const r = baseRadius * kindOffset * (0.65 + 0.55 * hashString(n.id + '_r'));
        const deg = Number(n.degree || 0);
        return {
          ...n,
          x: old ? old.x : Math.cos(angle) * r,
          y: old ? old.y : Math.sin(angle) * r,
          vx: 0,
          vy: 0,
          fx: null,
          fy: null,
          radius: Math.min(18, 6.5 + Math.sqrt(deg) * 2.4),
        };
      });

      this.nodeMap = new Map(this.nodes.map(n => [n.id, n]));
      this.adj = new Map(this.nodes.map(n => [n.id, new Set()]));
      this.edges = [];
      for (const e of rawEdges) {
        const s = this.nodeMap.get(e.source);
        const t = this.nodeMap.get(e.target);
        if (!s || !t) continue;
        this.edges.push({ ...e, sourceNode: s, targetNode: t });
        this.adj.get(s.id).add(t.id);
        this.adj.get(t.id).add(s.id);
      }

      this.alpha = 1.0;
      if (prevPos.size === 0) {
        this.tx = this.width / 2;
        this.ty = this.height / 2;
        this.scale = count > 30 ? 0.78 : 1.0;
      }
    }

    reheat() {
      this.alpha = 1.0;
    }

    _zoomAt(sx, sy, factor) {
      const nextScale = Math.max(0.18, Math.min(4.0, this.scale * factor));
      const actualFactor = nextScale / this.scale;
      this.tx = sx - (sx - this.tx) * actualFactor;
      this.ty = sy - (sy - this.ty) * actualFactor;
      this.scale = nextScale;
    }

    zoomIn() {
      this._zoomAt(this.width / 2, this.height / 2, 1.25);
    }

    zoomOut() {
      this._zoomAt(this.width / 2, this.height / 2, 0.8);
    }

    fitToView() {
      if (!this.nodes.length) {
        this.tx = this.width / 2;
        this.ty = this.height / 2;
        this.scale = 1;
        return;
      }
      let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
      for (const n of this.nodes) {
        minX = Math.min(minX, n.x - 30);
        maxX = Math.max(maxX, n.x + 30);
        minY = Math.min(minY, n.y - 30);
        maxY = Math.max(maxY, n.y + 30);
      }
      const bw = Math.max(120, maxX - minX);
      const bh = Math.max(120, maxY - minY);
      const scale = Math.max(0.22, Math.min(1.8, Math.min((this.width * 0.78) / bw, (this.height * 0.78) / bh)));
      const cx = (minX + maxX) / 2;
      const cy = (minY + maxY) / 2;
      this.scale = scale;
      this.tx = this.width / 2 - cx * scale;
      this.ty = this.height / 2 - cy * scale;
    }

    _screenToWorld(sx, sy) {
      return {
        x: (sx - this.tx) / this.scale,
        y: (sy - this.ty) / this.scale,
      };
    }

    _hitTest(sx, sy) {
      const world = this._screenToWorld(sx, sy);
      const pad = 6 / this.scale;
      for (let i = this.nodes.length - 1; i >= 0; i--) {
        const n = this.nodes[i];
        const d = Math.hypot(world.x - n.x, world.y - n.y);
        if (d <= n.radius + pad) return n;
      }
      return null;
    }

    _stepPhysics() {
      if (this.alpha < 0.008 || this.nodes.length === 0) return;

      const nodes = this.nodes;
      const nCount = nodes.length;
      const repulsion = nCount > 80 ? 2200 : 3400;
      const gravity = 0.018;
      const damping = 0.84;

      // Pairwise repulsion
      for (let i = 0; i < nCount; i++) {
        const a = nodes[i];
        for (let j = i + 1; j < nCount; j++) {
          const b = nodes[j];
          let dx = b.x - a.x;
          let dy = b.y - a.y;
          let distSq = dx * dx + dy * dy;
          if (distSq < 16) {
            dx = (hashString(a.id) - 0.5) * 4;
            dy = (hashString(b.id) - 0.5) * 4;
            distSq = 16;
          }
          if (distSq > 260000) continue;
          const force = (repulsion * this.alpha) / distSq;
          const invDist = 1 / Math.sqrt(distSq);
          const fx = dx * invDist * force;
          const fy = dy * invDist * force;
          a.vx -= fx;
          a.vy -= fy;
          b.vx += fx;
          b.vy += fy;
        }
      }

      // Edge spring attraction
      for (const e of this.edges) {
        const a = e.sourceNode;
        const b = e.targetNode;
        const dx = b.x - a.x;
        const dy = b.y - a.y;
        const dist = Math.hypot(dx, dy) || 1;
        const rest = e.relation === 'same_project' ? 85 : e.relation === 'schema' ? 95 : 135;
        const strength = e.relation === 'same_project' ? 0.06 : 0.045;
        const force = (dist - rest) * strength * this.alpha;
        const fx = (dx / dist) * force;
        const fy = (dy / dist) * force;
        a.vx += fx;
        a.vy += fy;
        b.vx -= fx;
        b.vy -= fy;
      }

      // Center gravity & integration
      for (const n of nodes) {
        if (n.fx !== null && n.fy !== null) {
          n.x = n.fx;
          n.y = n.fy;
          n.vx = 0;
          n.vy = 0;
          continue;
        }
        n.vx += -n.x * gravity * this.alpha;
        n.vy += -n.y * gravity * this.alpha;
        n.vx *= damping;
        n.vy *= damping;
        n.x += Math.max(-18, Math.min(18, n.vx));
        n.y += Math.max(-18, Math.min(18, n.vy));
      }

      this.alpha *= 0.985;
    }

    _draw() {
      const ctx = this.ctx;
      const palette = NODE_COLORS[this.theme];
      ctx.save();
      ctx.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);
      ctx.clearRect(0, 0, this.width, this.height);

      ctx.translate(this.tx, this.ty);
      ctx.scale(this.scale, this.scale);

      const focusId = this.hoveredId || this.selectedId;
      const neighbors = focusId && this.adj.has(focusId) ? this.adj.get(focusId) : null;
      const query = this.highlightQuery;

      // Draw edges
      for (const e of this.edges) {
        const a = e.sourceNode;
        const b = e.targetNode;
        const isHighlighted = focusId && (a.id === focusId || b.id === focusId);
        const dimmed = Boolean(focusId && !isHighlighted);

        ctx.save();
        if (dimmed) ctx.globalAlpha = 0.14;
        if (e.relation === 'implicit_fk') ctx.setLineDash([4, 4]);
        else if (e.relation === 'same_project') ctx.setLineDash([2, 4]);

        ctx.strokeStyle = isHighlighted
          ? palette.edgeActive
          : e.relation === 'implicit_fk'
          ? palette.edgeImplicit
          : e.relation === 'uses_table' || e.relation === 'same_project'
          ? palette.edgePrism
          : e.relation === 'fk'
          ? palette.edgeFk
          : palette.edge;
        ctx.lineWidth = isHighlighted ? 1.8 / Math.sqrt(this.scale) : 1.1 / Math.sqrt(this.scale);

        ctx.beginPath();
        ctx.moveTo(a.x, a.y);
        ctx.lineTo(b.x, b.y);
        ctx.stroke();

        // Directional arrowhead
        const dx = b.x - a.x;
        const dy = b.y - a.y;
        const dist = Math.hypot(dx, dy);
        if (dist > b.radius + a.radius + 6) {
          const ux = dx / dist;
          const uy = dy / dist;
          const tipX = b.x - ux * (b.radius + 3);
          const tipY = b.y - uy * (b.radius + 3);
          const arrowLen = isHighlighted ? 7 : 5;
          const angle = Math.atan2(dy, dx);
          ctx.setLineDash([]);
          ctx.fillStyle = ctx.strokeStyle;
          ctx.beginPath();
          ctx.moveTo(tipX, tipY);
          ctx.lineTo(tipX - arrowLen * Math.cos(angle - 0.42), tipY - arrowLen * Math.sin(angle - 0.42));
          ctx.lineTo(tipX - arrowLen * Math.cos(angle + 0.42), tipY - arrowLen * Math.sin(angle + 0.42));
          ctx.closePath();
          ctx.fill();
        }

        // Edge label on hover/select
        if (isHighlighted && e.label && this.scale >= 0.45) {
          const mx = (a.x + b.x) / 2;
          const my = (a.y + b.y) / 2;
          ctx.setLineDash([]);
          ctx.font = `500 ${Math.max(9, 10 / Math.sqrt(this.scale))}px -apple-system, BlinkMacSystemFont, sans-serif`;
          ctx.textAlign = 'center';
          ctx.textBaseline = 'middle';
          ctx.fillStyle = palette.textMuted;
          ctx.fillText(e.label, mx, my - 6);
        }
        ctx.restore();
      }

      // Draw nodes
      for (const n of this.nodes) {
        const isFocus = n.id === focusId;
        const isNeighbor = neighbors && neighbors.has(n.id);
        const matchesQuery = !query || n.label.toLowerCase().includes(query) || n.id.toLowerCase().includes(query);
        const dimmed = (focusId && !isFocus && !isNeighbor) || (query && !matchesQuery);

        const color = palette[n.kind] || palette.database_table;

        ctx.save();
        if (dimmed) ctx.globalAlpha = 0.2;

        // Glow/ring for selected or hovered node
        if (isFocus || (query && matchesQuery)) {
          ctx.beginPath();
          ctx.arc(n.x, n.y, n.radius + 4, 0, Math.PI * 2);
          ctx.fillStyle = isFocus ? 'rgba(96, 165, 250, 0.25)' : 'rgba(251, 191, 36, 0.25)';
          ctx.fill();
        }

        ctx.beginPath();
        ctx.arc(n.x, n.y, n.radius, 0, Math.PI * 2);
        ctx.fillStyle = n.kind === 'unresolved' ? 'transparent' : color;
        ctx.fill();

        if (n.kind === 'unresolved') {
          ctx.setLineDash([3, 3]);
          ctx.strokeStyle = color;
          ctx.lineWidth = 1.5;
          ctx.stroke();
        } else if (n.id === this.selectedId || isFocus) {
          ctx.strokeStyle = palette.ring;
          ctx.lineWidth = 1.8;
          ctx.stroke();
        }

        // Node label
        const shouldDrawLabel =
          isFocus ||
          isNeighbor ||
          (query && matchesQuery) ||
          (this.showLabels && (this.scale >= 0.72 || n.degree >= 2 || this.nodes.length <= 24));

        if (shouldDrawLabel) {
          const fontSize = isFocus ? 12 : 10.5;
          ctx.font = `${isFocus ? '600' : '500'} ${fontSize}px -apple-system, BlinkMacSystemFont, sans-serif`;
          ctx.textAlign = 'center';
          ctx.textBaseline = 'top';
          ctx.fillStyle = isFocus ? palette.text : palette.textMuted;
          ctx.fillText(n.label, n.x, n.y + n.radius + 4);
        }

        ctx.restore();
      }

      ctx.restore();
    }

    _startLoop() {
      const tick = () => {
        this._stepPhysics();
        this._draw();
        this.rafId = global.requestAnimationFrame(tick);
      };
      this.rafId = global.requestAnimationFrame(tick);
    }

    destroy() {
      if (this.rafId !== null) {
        global.cancelAnimationFrame(this.rafId);
        this.rafId = null;
      }
      if (this._ro) this._ro.disconnect();
      global.removeEventListener('resize', this._onResize);
      this.canvas.removeEventListener('mousedown', this._onMouseDown);
      global.removeEventListener('mousemove', this._onMouseMove);
      global.removeEventListener('mouseup', this._onMouseUp);
      this.canvas.removeEventListener('dblclick', this._onDblClick);
      this.canvas.removeEventListener('wheel', this._onWheel);
      this.canvas.removeEventListener('mouseleave', this._onMouseLeave);
    }
  }

  global.IridesGraphEngine = IridesGraphEngine;
})(window);
