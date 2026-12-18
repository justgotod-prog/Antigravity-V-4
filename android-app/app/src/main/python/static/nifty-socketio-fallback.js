/*
 * NIFTY local Socket.IO event client.
 * Implements the Engine.IO v4 WebSocket handshake and the Socket.IO event API
 * used by this dashboard (on/emit/connected + automatic reconnect). Keeping
 * this file local removes the runtime CDN dependency.
 */
(function (global) {
  'use strict';
  if (global.io) return;

  function io(baseUrl, options) {
    options = options || {};
    var socket = {
      connected: false,
      _listeners: Object.create(null),
      _ws: null,
      _closedByUser: false,
      _retryTimer: null,
      _heartbeatTimer: null,
      _heartbeatTimeoutMs: 90000,
      _retryDelay: Number(options.reconnectionDelay) || 1000,
      _maxRetryDelay: Number(options.reconnectionDelayMax) || 10000,
      on: function (name, fn) {
        if (typeof fn === 'function') (this._listeners[name] || (this._listeners[name] = [])).push(fn);
        return this;
      },
      off: function (name, fn) {
        var list = this._listeners[name] || [];
        this._listeners[name] = fn ? list.filter(function (item) { return item !== fn; }) : [];
        return this;
      },
      emit: function (name, payload) {
        if (this.connected && this._ws && this._ws.readyState === WebSocket.OPEN) {
          this._ws.send('42' + JSON.stringify([name, payload]));
        }
        return this;
      },
      disconnect: function () {
        this._closedByUser = true;
        if (this._retryTimer) { clearTimeout(this._retryTimer); this._retryTimer = null; }
        if (this._heartbeatTimer) { clearTimeout(this._heartbeatTimer); this._heartbeatTimer = null; }
        if (this._ws) this._ws.close();
        return this;
      },
      connect: function () {
        this._closedByUser = false;
        if (this._retryTimer) { clearTimeout(this._retryTimer); this._retryTimer = null; }
        connectNow();
        return this;
      }
    };

    function clearHeartbeat() {
      if (socket._heartbeatTimer) {
        clearTimeout(socket._heartbeatTimer);
        socket._heartbeatTimer = null;
      }
    }

    function armHeartbeat(ws) {
      clearHeartbeat();
      if (socket._closedByUser || socket._ws !== ws) return;
      socket._heartbeatTimer = setTimeout(function () {
        if (socket._ws !== ws || socket._closedByUser) return;
        socket.connected = false;
        try { ws.close(); } catch (e) {}
      }, socket._heartbeatTimeoutMs);
    }

    function fire(name, value) {
      (socket._listeners[name] || []).slice().forEach(function (fn) {
        try { fn(value); } catch (err) { setTimeout(function () { throw err; }, 0); }
      });
    }

    function makeWsUrl() {
      var raw = baseUrl || global.location.href;
      var url = new URL(raw, global.location.href);
      url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:';
      url.pathname = url.pathname.replace(/\/$/, '') + '/socket.io/';
      url.search = 'EIO=4&transport=websocket';
      url.hash = '';
      return url.toString();
    }

    function scheduleReconnect() {
      if (socket._closedByUser || socket._retryTimer) return;
      var delay = socket._retryDelay;
      socket._retryTimer = setTimeout(function () {
        socket._retryTimer = null;
        connectNow();
      }, delay);
      socket._retryDelay = Math.min(socket._maxRetryDelay, Math.max(1000, delay * 2));
    }

    function connectNow() {
      if (socket._closedByUser || (socket._ws && (socket._ws.readyState === WebSocket.CONNECTING || socket._ws.readyState === WebSocket.OPEN))) return;
      var ws;
      try { ws = new WebSocket(makeWsUrl()); }
      catch (err) { fire('connect_error', err); scheduleReconnect(); return; }
      socket._ws = ws;
      var namespaceConnected = false;
      ws.onopen = function () {
        if (socket._ws !== ws) return;
        armHeartbeat(ws);
      };
      ws.onmessage = function (message) {
        if (socket._ws !== ws) return;
        armHeartbeat(ws);
        var packet = String(message.data || '');
        if (packet.charAt(0) === '0') {
          try {
            var meta = JSON.parse(packet.slice(1) || '{}');
            var pi = Number(meta.pingInterval) || 25000;
            var pt = Number(meta.pingTimeout) || 60000;
            socket._heartbeatTimeoutMs = Math.max(15000, pi + pt + 5000);
            armHeartbeat(ws);
          } catch (e) {}
          // Engine.IO open; connect the default Socket.IO namespace.
          ws.send('40');
          return;
        }
        if (packet === '2' || packet.indexOf('2') === 0) {
          ws.send('3' + packet.slice(1));
          return;
        }
        if (packet.indexOf('40') === 0) {
          namespaceConnected = true;
          socket.connected = true;
          socket._retryDelay = Number(options.reconnectionDelay) || 1000;
          fire('connect');
          return;
        }
        if (packet.indexOf('41') === 0) {
          socket.connected = false;
          fire('disconnect', 'io server disconnect');
          ws.close();
          return;
        }
        if (packet.indexOf('44') === 0) {
          fire('connect_error', new Error(packet.slice(2)));
          return;
        }
        if (packet.indexOf('42') === 0) {
          try {
            var data = JSON.parse(packet.slice(2));
            if (Array.isArray(data) && typeof data[0] === 'string') fire(data[0], data[1]);
          } catch (err) { fire('connect_error', err); }
        }
      };
      ws.onerror = function () {
        if (socket._ws !== ws) return;
        fire('connect_error', new Error('Local Socket.IO WebSocket connection failed'));
      };
      ws.onclose = function () {
        if (socket._ws !== ws) return;
        clearHeartbeat();
        socket._ws = null;
        var wasConnected = socket.connected || namespaceConnected;
        socket.connected = false;
        if (wasConnected) fire('disconnect', 'transport close');
        scheduleReconnect();
      };
    }

    connectNow();
    return socket;
  }

  global.io = io;
})(window);
