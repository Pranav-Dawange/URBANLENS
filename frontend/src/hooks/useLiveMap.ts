/**
 * src/hooks/useLiveMap.ts
 * =======================
 * React hook for real-time heat hotspot updates via WebSocket.
 *
 * Connects to the backend /ws/live-map endpoint and automatically
 * receives updated hotspot rankings every 60 seconds.
 * Falls back to polling /hotspots/realtime if WebSocket fails.
 *
 * Usage:
 *   const { hotspots, lastUpdated, isLive, mode } = useLiveHotspots();
 */

import { useEffect, useRef, useState, useCallback } from 'react';
import { getRealtimeHotspots, type Hotspot } from '../api/api';

export interface LiveHotspot extends Hotspot {
  predicted_lst_realtime?: number;
  lst_adjustment_c?: number;
  rank_realtime?: number;
  atmosphere_source?: string;
}

interface UseLiveHotspotsResult {
  hotspots: LiveHotspot[];
  lastUpdated: Date | null;
  isLive: boolean;
  mode: 'websocket' | 'polling' | 'static';
  connectionStatus: 'connecting' | 'connected' | 'disconnected' | 'error';
}

const WS_URL =
  (import.meta as any).env?.VITE_WS_URL ?? 'ws://localhost:8000/ws/live-map';

export function useLiveHotspots(enabled = true): UseLiveHotspotsResult {
  const [hotspots, setHotspots] = useState<LiveHotspot[]>([]);
  const [lastUpdated, setLastUpdated] = useState<Date | null>(null);
  const [isLive, setIsLive] = useState(false);
  const [mode, setMode] = useState<'websocket' | 'polling' | 'static'>('static');
  const [connectionStatus, setConnectionStatus] = useState<
    'connecting' | 'connected' | 'disconnected' | 'error'
  >('disconnected');

  const wsRef = useRef<WebSocket | null>(null);
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const reconnectRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  // ── Polling fallback ──────────────────────────────────────────────────
  const startPolling = useCallback(() => {
    if (pollRef.current) return;
    setMode('polling');
    setIsLive(true);

    const doPoll = async () => {
      try {
        const data = await getRealtimeHotspots(50);
        setHotspots(data as LiveHotspot[]);
        setLastUpdated(new Date());
      } catch {
        // silent – keep existing data
      }
    };

    doPoll();
    pollRef.current = setInterval(doPoll, 60_000);
  }, []);

  const stopPolling = useCallback(() => {
    if (pollRef.current) {
      clearInterval(pollRef.current);
      pollRef.current = null;
    }
  }, []);

  // ── WebSocket connection ───────────────────────────────────────────────
  const connect = useCallback(() => {
    if (!enabled) return;

    setConnectionStatus('connecting');
    const ws = new WebSocket(WS_URL);
    wsRef.current = ws;

    ws.onopen = () => {
      setConnectionStatus('connected');
      setMode('websocket');
      setIsLive(true);
      stopPolling();
    };

    ws.onmessage = (event) => {
      try {
        const msg = JSON.parse(event.data);
        if (msg.type === 'hotspot_update' && Array.isArray(msg.hotspots)) {
          setHotspots(msg.hotspots as LiveHotspot[]);
          setLastUpdated(new Date(msg.timestamp ?? Date.now()));
        }
      } catch {
        // ignore malformed message
      }
    };

    ws.onerror = () => {
      setConnectionStatus('error');
      setIsLive(false);
    };

    ws.onclose = () => {
      setConnectionStatus('disconnected');
      setIsLive(false);
      wsRef.current = null;

      // Fall back to polling, then try reconnect in 30s
      startPolling();
      reconnectRef.current = setTimeout(() => {
        stopPolling();
        connect();
      }, 30_000);
    };
  }, [enabled, startPolling, stopPolling]);

  useEffect(() => {
    if (!enabled) return;

    connect();

    return () => {
      wsRef.current?.close();
      stopPolling();
      if (reconnectRef.current) clearTimeout(reconnectRef.current);
    };
  }, [enabled, connect, stopPolling]);

  return { hotspots, lastUpdated, isLive, mode, connectionStatus };
}
