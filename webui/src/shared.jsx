import React, { useEffect, useRef, useState } from "react";
import { Alert } from "antd";

export async function api(path, data, signal) {
  const response = await fetch("/api/" + path, {
    method: data === undefined ? "GET" : "POST",
    signal,
    headers: { "Content-Type": "application/json", "X-WebUI-Request": "1" },
    body: data === undefined ? undefined : JSON.stringify(data),
  });
  const result = await response.json().catch(() => ({}));
  if (!response.ok)
    throw Object.assign(new Error(result.error || "读取失败，请稍后重试。"), {
      status: response.status,
    });
  return result;
}

export function useLoad(load, deps) {
  const [state, set] = useState({ loading: true });
  useEffect(() => {
    const controller = new AbortController();
    set({ loading: true });
    load(controller.signal)
      .then((data) => {
        if (!controller.signal.aborted) set({ data });
      })
      .catch((error) => {
        if (!controller.signal.aborted) set({ error });
      });
    return () => controller.abort();
  }, deps);
  return state;
}

export function useSaved(key) {
  const [value, set] = useState(() => {
    try {
      return JSON.parse(localStorage.getItem(key)) || {};
    } catch {
      return {};
    }
  });
  const [failed, setFailed] = useState(false);
  const latest = useRef(value);
  function save(change) {
    const next = typeof change === "function" ? change(latest.current) : change;
    latest.current = next;
    set(next);
    try {
      localStorage.setItem(key, JSON.stringify(next));
      setFailed(false);
    } catch {
      setFailed(true);
    }
  }
  return [value, save, failed];
}

export function Problem({ error }) {
  return (
    error && <Alert type="error" showIcon title={error.message || error} />
  );
}
