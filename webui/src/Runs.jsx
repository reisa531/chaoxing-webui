import React, { useEffect, useState } from "react";
import { Button, Empty, Progress, Spin, Table, Tag } from "antd";
import { HistoryOutlined, ReloadOutlined } from "@ant-design/icons";
import { api, Problem } from "./shared";

const names = {
  running: "进行中",
  finished: "已结束",
  interrupted: "已中断",
  success: "已处理",
  skipped: "已跳过",
  pending: "待处理",
  failed: "失败",
};
const color = {
  running: "processing",
  success: "success",
  failed: "error",
  interrupted: "warning",
};
const timestamp = (value) =>
  new Date(value).toLocaleString("zh-CN", { hour12: false });
export default function Runs() {
  const [runs, setRuns] = useState(null);
  const [error, setError] = useState(null);
  const [selected, select] = useState("");
  const [tick, retry] = useState(0);
  useEffect(() => {
    let stopped = false,
      timer;
    const controller = new AbortController();
    async function poll() {
      try {
        const data = await api("runs", undefined, controller.signal);
        if (!stopped) {
          setRuns(data);
          setError(null);
        }
      } catch (e) {
        if (!stopped) setError(e);
      }
      if (!stopped) timer = setTimeout(poll, 4000);
    }
    poll();
    return () => {
      stopped = true;
      clearTimeout(timer);
      controller.abort();
    };
  }, [tick]);
  const active = runs?.find((r) => r.id === selected) || runs?.[0];
  const ended = active
    ? active.success + active.failed + active.skipped + (active.pending || 0)
    : 0;
  return (
    <>
      <div className="page-title">
        <div>
          <h1>运行记录</h1>
          <p>本机网页任务与命令行的章节处理进度，每 4 秒刷新。</p>
        </div>
        <Button icon={<ReloadOutlined />} onClick={() => retry(tick + 1)}>
          刷新记录
        </Button>
      </div>
      <Problem error={error} />
      {!runs && !error && <Spin />}
      {runs?.length === 0 && (
        <div className="panel runs-empty">
          <HistoryOutlined />
          <h2>暂无运行记录</h2>
          <p>开始学习任务后，可以在这里查看进度和结果。</p>
        </div>
      )}
      {active && (
        <div className="run-grid">
          <section className="panel run-list">
            <h3>最近运行</h3>
            {runs.map((r) => (
              <button
                aria-pressed={active.id === r.id}
                key={r.id}
                onClick={() => select(r.id)}
              >
                <span>
                  {timestamp(r.started)}
                  <small className="run-origin">
                    {r.source === "webui" ? "网页任务" : "命令行"}
                  </small>
                </span>
                <Tag color={color[r.status]}>{names[r.status]}</Tag>
              </button>
            ))}
          </section>
          <section className="panel run-detail">
            <div className="section-heading">
              <h2>章节处理进度</h2>
              <Tag color={color[active.status]}>{names[active.status]}</Tag>
            </div>
            <p>
              {ended} / {active.total} 个章节已处理
            </p>
            <Progress
              percent={
                active.total ? Math.round((ended * 100) / active.total) : 0
              }
              strokeColor="#2b4c7e"
              showInfo={false}
            />
            <div className="metrics">
              {[
                "success",
                "skipped",
                "failed",
                ...(active.pending ? ["pending"] : []),
              ].map((k) => (
                <div key={k}>
                  <span>{names[k]}</span>
                  <strong>{active[k]}</strong>
                </div>
              ))}
            </div>
            {active.active?.length > 0 && (
              <div className="working">
                <h3>正在处理</h3>
                <ul>
                  {active.active.map((item, index) => (
                    <li key={index}>
                      {item.chapter}{" "}
                      <span className="muted">· {item.course}</span>
                    </li>
                  ))}
                </ul>
              </div>
            )}
            <h3>最近章节记录</h3>
            <Table
              size="small"
              rowKey="row"
              pagination={{
                pageSize: 8,
                hideOnSinglePage: true,
                showSizeChanger: false,
              }}
              dataSource={[...active.events]
                .reverse()
                .map((e, i) => ({ ...e, row: i }))}
              locale={{
                emptyText: (
                  <Empty
                    image={Empty.PRESENTED_IMAGE_SIMPLE}
                    description="等待首个章节结果"
                  />
                ),
              }}
              columns={[
                {
                  title: "课程 / 章节",
                  key: "chapter",
                  render: (_, e) => (
                    <div>
                      <strong>{e.chapter}</strong>
                      <div className="muted">{e.course}</div>
                      {e.reason && <div>{e.reason}</div>}
                    </div>
                  ),
                },
                {
                  title: "时间",
                  dataIndex: "time",
                  width: 92,
                  render: (t) =>
                    new Date(t).toLocaleTimeString("zh-CN", { hour12: false }),
                },
                {
                  title: "结果",
                  dataIndex: "outcome",
                  width: 80,
                  render: (k) => <Tag color={color[k]}>{names[k]}</Tag>,
                },
              ]}
            />
          </section>
        </div>
      )}
    </>
  );
}
