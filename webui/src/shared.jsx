import { DownOutlined } from "@ant-design/icons";
import React, { useEffect, useRef, useState } from "react";
import { Alert, App as AntApp, Button, Dropdown, Space } from "antd";

export function OfficialButton({
  owner,
  course,
  chapter,
  view,
  views,
  loadDirectory,
  children,
  ...props
}) {
  const { message } = AntApp.useApp();
  const [opening, setOpening] = useState(false);
  async function open(selectedView) {
    setOpening(true);
    const path =
      chapter == null
        ? course
          ? `courses/${encodeURIComponent(course)}/official`
          : "official"
        : `courses/${encodeURIComponent(course)}/chapters/${encodeURIComponent(chapter)}/official`;
    try {
      if (loadDirectory && chapter != null)
        await api(`courses/${encodeURIComponent(course)}/chapters`);
      await api(path, { owner, view: selectedView });
      message.success("已在本机学习通窗口打开");
    } catch (error) {
      message.error(error.message);
    } finally {
      setOpening(false);
    }
  }
  const button = (
    <Button
      title="使用当前账号在本机浏览器中打开"
      {...props}
      onClick={() => open(view)}
      loading={opening}
      aria-busy={opening}
    >
      {children}
    </Button>
  );
  if (!views) return button;
  return (
    <Space.Compact>
      {button}
      <Dropdown
        disabled={opening}
        trigger={["click"]}
        menu={{
          items: views,
          onClick: ({ key }) => open(key),
        }}
      >
        <Button
          type="text"
          size="small"
          aria-label="选择官网内容"
          icon={<DownOutlined />}
        />
      </Dropdown>
    </Space.Compact>
  );
}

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
