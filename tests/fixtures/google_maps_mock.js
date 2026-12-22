/* Minimal in-browser mock of the Google Maps JavaScript API surface used by the
   map page.  It projects with Web Mercator so overlay alignment and viewport
   preservation can be tested without network access or a Google API key. */
(function () {
  var TILE = 256;
  var state = {
    maps: [],
    overlays: [],
    dataLayers: [],
    lastMap: null,
    scriptUrls: [],
  };

  function LatLng(lat, lng) {
    if (lat && typeof lat === 'object') { lng = lat.lng; lat = lat.lat; }
    this._lat = +lat;
    this._lng = +lng;
  }
  LatLng.prototype.lat = function () { return this._lat; };
  LatLng.prototype.lng = function () { return this._lng; };

  function LatLngBounds(literal) {
    if (literal && literal.north !== undefined) {
      this._s = +literal.south; this._n = +literal.north;
      this._w = +literal.west; this._e = +literal.east;
    } else {
      this._s = 90; this._n = -90; this._w = 180; this._e = -180;
    }
  }
  LatLngBounds.prototype.getNorthEast = function () { return new LatLng(this._n, this._e); };
  LatLngBounds.prototype.getSouthWest = function () { return new LatLng(this._s, this._w); };
  LatLngBounds.prototype.getCenter = function () { return new LatLng((this._n + this._s) / 2, (this._e + this._w) / 2); };
  LatLngBounds.prototype.extend = function (ll) {
    var la = typeof ll.lat === 'function' ? ll.lat() : ll.lat;
    var ln = typeof ll.lng === 'function' ? ll.lng() : ll.lng;
    this._s = Math.min(this._s, la); this._n = Math.max(this._n, la);
    this._w = Math.min(this._w, ln); this._e = Math.max(this._e, ln);
    return this;
  };

  function world(lat, lng) {
    var s = Math.sin(lat * Math.PI / 180);
    return { x: (lng + 180) / 360 * TILE, y: (0.5 - Math.log((1 + s) / (1 - s)) / (4 * Math.PI)) * TILE };
  }
  function fromWorld(p) {
    var lng = p.x / TILE * 360 - 180;
    var n = Math.PI * (1 - 2 * p.y / TILE);
    var lat = Math.atan(Math.sinh(n)) * 180 / Math.PI;
    return new LatLng(lat, lng);
  }
  function sizeOf(el) {
    var r = el && el.getBoundingClientRect ? el.getBoundingClientRect() : { width: 900, height: 700 };
    return { w: r.width > 0 ? r.width : 900, h: r.height > 0 ? r.height : 700 };
  }

  function GMap(el, opts) {
    opts = opts || {};
    this._el = el;
    this._listeners = {};
    this._overlays = [];
    this._dataLayers = [];
    this.options = opts;
    this.mapTypeId = opts.mapTypeId || 'roadmap';
    var c = opts.center || { lat: 23.06, lng: 72.355 };
    this._centerWorld = world(c.lat, c.lng);
    this._zoom = opts.zoom || 12;
    this._fitCalls = [];
    this._zoomCalls = [];
    state.maps.push(this);
    state.lastMap = this;
  }
  GMap.prototype.addListener = function (ev, fn) {
    (this._listeners[ev] = this._listeners[ev] || []).push(fn);
    return { remove: function () {} };
  };
  GMap.prototype._emit = function (ev) {
    var ls = this._listeners[ev] || [];
    ls.slice().forEach(function (fn) { fn(); });
    if (ev === 'resize' || ev === 'bounds_changed' || ev === 'idle' || ev === 'projection_changed') {
      this._drawOverlays();
    }
  };
  GMap.prototype._drawOverlays = function () {
    this._overlays.slice().forEach(function (ov) {
      if (typeof ov.draw === 'function') ov.draw();
    });
  };
  GMap.prototype._changed = function () {
    this._emit('bounds_changed');
    this._emit('idle');
  };
  GMap.prototype._size = function () { return sizeOf(this._el); };
  GMap.prototype._scale = function () { return Math.pow(2, this._zoom); };
  GMap.prototype._project = function (lat, lng) {
    var s = this._size(), w = world(lat, lng), k = this._scale();
    return { x: (w.x - this._centerWorld.x) * k + s.w / 2, y: (w.y - this._centerWorld.y) * k + s.h / 2 };
  };
  GMap.prototype._unproject = function (px, py) {
    var s = this._size(), k = this._scale();
    return fromWorld({ x: this._centerWorld.x + (px - s.w / 2) / k, y: this._centerWorld.y + (py - s.h / 2) / k });
  };
  GMap.prototype.setMapTypeId = function (id) { this.mapTypeId = id; this._drawOverlays(); };
  GMap.prototype.getMapTypeId = function () { return this.mapTypeId; };
  GMap.prototype.getZoom = function () { return this._zoom; };
  GMap.prototype.setZoom = function (z) { this._zoom = z; this._zoomCalls.push(z); this._changed(); };
  GMap.prototype.getCenter = function () { return fromWorld(this._centerWorld); };
  GMap.prototype.panTo = function (ll) {
    var la = typeof ll.lat === 'function' ? ll.lat() : ll.lat;
    var ln = typeof ll.lng === 'function' ? ll.lng() : ll.lng;
    var w = world(la, ln);
    this._centerWorld = { x: w.x, y: w.y };
    this._changed();
  };
  GMap.prototype.fitBounds = function (bounds, padding) {
    var s = this._size();
    var ne = bounds.getNorthEast(), sw = bounds.getSouthWest();
    var nw = world(ne.lat(), sw.lng()), se = world(sw.lat(), ne.lng());
    var minX = Math.min(nw.x, se.x), maxX = Math.max(nw.x, se.x);
    var minY = Math.min(nw.y, se.y), maxY = Math.max(nw.y, se.y);
    var pad = typeof padding === 'number' ? padding : 0;
    var availW = Math.max(50, s.w - 2 * pad), availH = Math.max(50, s.h - 2 * pad);
    var dx = Math.max(1e-9, maxX - minX), dy = Math.max(1e-9, maxY - minY);
    var z = Math.log2(Math.min(availW / dx, availH / dy));
    this._zoom = Math.min(21, Math.max(1, z));
    this._centerWorld = { x: (minX + maxX) / 2, y: (minY + maxY) / 2 };
    this._fitCalls.push({ bounds: bounds, padding: padding, zoom: this._zoom });
    this._changed();
  };
  GMap.prototype.getBounds = function () {
    var s = this._size();
    var sw = this._unproject(0, s.h), ne = this._unproject(s.w, 0);
    return new LatLngBounds({ north: ne.lat(), south: sw.lat(), west: sw.lng(), east: ne.lng() });
  };

  function OverlayView() {
    this.map = null;
    this.onAdd = null;
    this.draw = null;
    this.onRemove = null;
  }
  OverlayView.prototype.setMap = function (map) {
    var prev = this.map;
    if (prev && prev._overlays) {
      var idx = prev._overlays.indexOf(this);
      if (idx >= 0) prev._overlays.splice(idx, 1);
      if (typeof this.onRemove === 'function') this.onRemove();
    }
    this.map = map;
    if (map) {
      map._overlays.push(this);
      state.overlays.push(this);
      if (typeof this.onAdd === 'function') this.onAdd();
      if (typeof this.draw === 'function') this.draw();
    }
  };
  OverlayView.prototype.getProjection = function () {
    var map = this.map;
    if (!map) return null;
    function llOf(ll) {
      return { lat: typeof ll.lat === 'function' ? ll.lat() : ll.lat, lng: typeof ll.lng === 'function' ? ll.lng() : ll.lng };
    }
    return {
      fromLatLngToContainerPixel: function (ll) { var p = llOf(ll); return map._project(p.lat, p.lng); },
      fromLatLngToDivPixel: function (ll) { var p = llOf(ll); return map._project(p.lat, p.lng); },
      fromDivPixelToLatLng: function (p) { return map._unproject(p.x, p.y); },
      fromContainerPixelToLatLng: function (p) { return map._unproject(p.x, p.y); },
      getWorldWidth: function () { return TILE; },
    };
  };

  function Data(opts) {
    opts = opts || {};
    this.map = opts.map || null;
    this.features = [];
    this.styleFn = null;
    this.overrides = new Map();
    this.listeners = {};
    this.styleCalls = 0;
    this.overrideCalls = 0;
    if (this.map) this.map._dataLayers.push(this);
    state.dataLayers.push(this);
  }
  Data.prototype.setStyle = function (fn) { this.styleFn = fn; this.styleCalls += 1; };
  Data.prototype.styleFor = function (f) { return this.styleFn ? this.styleFn(f) : null; };
  Data.prototype.overrideStyle = function (f, style) { this.overrides.set(f, style); this.overrideCalls += 1; };
  Data.prototype.revertStyle = function (f) { this.overrides.delete(f); };
  Data.prototype.addGeoJson = function (gj) {
    var self = this;
    (gj.features || []).forEach(function (feature) {
      var props = (feature && feature.properties) || {};
      var f = {};
      f.getProperty = function (k) { var v = props[k]; return v === undefined ? null : v; };
      self.features.push(f);
    });
    return this.features.length;
  };
  Data.prototype.forEach = function (cb) { this.features.slice().forEach(cb); };
  Data.prototype.addListener = function (ev, fn) {
    (this.listeners[ev] = this.listeners[ev] || []).push(fn);
    return { remove: function () {} };
  };
  Data.prototype.setMap = function (map) {
    this.map = map;
    if (map && map._dataLayers.indexOf(this) < 0) map._dataLayers.push(this);
  };

  var event = {
    trigger: function (obj, ev) { if (obj && typeof obj._emit === 'function') obj._emit(ev); },
    addListener: function (obj, ev, fn) {
      if (obj && typeof obj.addListener === 'function') return obj.addListener(ev, fn);
      return { remove: function () {} };
    },
  };

  window.google = {
    maps: {
      Map: GMap,
      OverlayView: OverlayView,
      Data: Data,
      LatLng: LatLng,
      LatLngBounds: LatLngBounds,
      event: event,
    },
  };

  state.fireDataEvent = function (dataLayer, type, feature, domEvent) {
    var ls = dataLayer.listeners[type] || [];
    ls.slice().forEach(function (fn) { fn({ feature: feature, domEvent: domEvent || { clientX: 0, clientY: 0 } }); });
  };
  state.featureForParcel = function (i) {
    var d = state.dataLayers[0];
    if (!d) return null;
    return d.features.find(function (f) { return f.getProperty('parcelIndex') === i; }) || null;
  };
  window.__gmMock = state;

  var src = (document.currentScript && document.currentScript.src) || '';
  state.scriptUrls.push(src);
  if (src) {
    var params = new URL(src).searchParams;
    var cb = params.get('callback');
    if (cb) setTimeout(function () { var fn = window[cb]; if (typeof fn === 'function') fn(); }, 0);
  }
})();
