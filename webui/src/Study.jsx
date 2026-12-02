import React, { useEffect, useRef, useState } from "react";
import {
  Alert,
  Button,
  Checkbox,
  Empty,
  Input,
  Progress,
  Space,
  Spin,
  Tabs,
  Tag,
} from "antd";
import { PlayCircleOutlined, SettingOutlined } from "@ant-design/icons";
import { api, OfficialButton, Problem } from "./shared";
import StudySettings from "./StudySettings";
const states = {
  running: "运行中",
  waiting: "待本人处理",
  paused: "已暂停",
  stopping: "正在停止",
  stopped: "已停止",
  failed: "失败",
  finished: "已结束",
};
const terminal = ["stopped", "failed", "finished"];
function clock(seconds) {
  const whole = Math.floor(seconds);
  return Math.floor(whole / 60) + ":" + String(whole % 60).padStart(2, "0");
}
export default function Study({ account, initialCourse }) {
  const [keys, select] = useState(
      initialCourse && account.courses.some((c) => c.key === initialCourse)
        ? [initialCourse]
        : [],
    ),
    [query, search] = useState(""),
    [job, setJob] = useState(null);
  const [profile, setProfile] = useState(null),
    [edit, open] = useState(false),
    [busy, setBusy] = useState(false),
    [error, fail] = useState(null);
  const [ready, setReady] = useState(false);
  const epoch = useRef(0);
  useEffect(() => {
    const ctl = new AbortController();
    let timer;
    api("study/settings", undefined, ctl.signal)
      .then(setProfile)
      .catch((e) => {
        if (!ctl.signal.aborted) fail(e);
      });
    async function poll() {
      const seq = epoch.current;
      try {
        const v = await api("study", undefined, ctl.signal);
        if (!ctl.signal.aborted && seq === epoch.current) {
          setJob(v);
          setReady(true);
        }
      } catch (e) {
        if (!ctl.signal.aborted) fail(e);
      }
      if (!ctl.signal.aborted) timer = setTimeout(poll, 1500);
    }
    poll();
    return () => {
      ctl.abort();
      clearTimeout(timer);
    };
  }, []);
  const active = job && !terminal.includes(job.state);
  async function control(op) {
    ++epoch.current;
    setBusy(true);
    fail(null);
    try {
      setJob(
        await api(
          op === "start" ? "study" : "study/" + job.id + "/" + op,
          op === "start" ? { courses: keys } : {},
        ),
      );
    } catch (e) {
      fail(e);
    } finally {
      ++epoch.current;
      setBusy(false);
    }
  }
  const matches = account.courses.filter((c) =>
    (c.title + " " + c.teacher).includes(query.trim()),
  );
  const mode = active ? job.mode : profile?.settings.study.mode;
  const done = job
    ? job.processed + job.skipped + job.failed + (job.pending || 0)
    : 0;
  return (
    <>
      <div className="page-title">
        <div>
          <h1>学习任务</h1>
          <p>
            {mode === "desktop"
              ? "桌面播放器 · 在独立窗口播放和作答。"
              : mode === "script"
                ? "纯脚本 · 直接处理章节测验，需要播放器的内容列入待处理。"
                : "静默后台 · 静音播放和作答，需要本人操作的章节列入待处理。"}
          </p>
        </div>
        <Button
          icon={<SettingOutlined />}
          disabled={!profile}
          onClick={() => open(true)}
        >
          学习设置
        </Button>
      </div>
      <Problem error={error} />
      <div className="study-grid">
        <section className="panel study-pick">
          <h2>选择课程</h2>
          <Input
            allowClear
            aria-label="筛选任务课程"
            placeholder="搜索课程或教师"
            value={query}
            onChange={(e) => search(e.target.value)}
          />
          <Checkbox
            disabled={!!active || !matches.length}
            checked={
              matches.length > 0 && matches.every((c) => keys.includes(c.key))
            }
            onChange={(e) =>
              select(
                e.target.checked
                  ? [...new Set([...keys, ...matches.map((c) => c.key)])]
                  : keys.filter((k) => !matches.some((c) => c.key === k)),
              )
            }
          >
            全选当前列表
          </Checkbox>
          <div className="study-courses">
            {matches.map((c) => (
              <Checkbox
                key={c.key}
                disabled={!!active}
                checked={keys.includes(c.key)}
                onChange={(e) =>
                  select(
                    e.target.checked
                      ? [...keys, c.key]
                      : keys.filter((k) => k !== c.key),
                  )
                }
              >
                <strong>{c.title}</strong>
                <small>{c.teacher}</small>
              </Checkbox>
            ))}
          </div>
          {!matches.length && (
            <Empty
              image={Empty.PRESENTED_IMAGE_SIMPLE}
              description="当前没有匹配课程"
            />
          )}
        </section>
        <section className="panel study-main">
          <Tabs
            items={[
              {
                key: "queue",
                label: "任务队列",
                children: (
                  <>
                    {!ready ? (
                      <Spin />
                    ) : !job ? (
                      <div className="study-idle">
                        <PlayCircleOutlined />
                        <h2>准备开始学习</h2>
                        <p>已选 {keys.length} 门课程</p>
                      </div>
                    ) : (
                      <>
                        <div className="section-heading">
                          <h2>{job.current || "本次任务"}</h2>
                          <Tag
                            color={
                              job.state === "running"
                                ? "processing"
                                : job.state === "failed"
                                  ? "error"
                                  : "default"
                            }
                          >
                            {states[job.state]}
                          </Tag>
                        </div>
                        <p>
                          已检查 {done} / {job.total} 个章节
                        </p>
                        <Progress
                          percent={
                            job.total ? Math.round((done * 100) / job.total) : 0
                          }
                          showInfo={false}
                        />
                        <p>
                          已处理 {job.processed} · 跳过 {job.skipped} · 失败{" "}
                          {job.failed}
                          {job.mediaFinished > 0 &&
                            ` · 已播完 ${job.mediaFinished} 段音视频`}
                          {job.pending > 0 && ` · 待处理 ${job.pending}`}
                        </p>
                        {job.detail && (
                          <Alert
                            showIcon
                            type={job.state === "waiting" ? "warning" : "info"}
                            title={job.detail}
                          />
                        )}
                        {job.playback && (
                          <p className="playback-status">
                            {job.state === "paused" || job.playback.paused
                              ? "暂停"
                              : job.playback.buffering
                                ? "缓冲中"
                                : "播放中"}
                            {" · "}
                            {clock(job.playback.position)}
                            {job.playback.duration != null &&
                              " / " + clock(job.playback.duration)}
                            {" · "}
                            {job.playback.rate}×
                          </p>
                        )}
                        {!!job.pendingItems?.length && (
                          <details>
                            <summary>
                              待处理事项（{job.pendingItems.length}）
                            </summary>
                            <ul>
                              {job.pendingItems.map((item, index) => (
                                <li key={index}>
                                  <a
                                    href={item.url}
                                    target="_blank"
                                    rel="noreferrer"
                                  >
                                    {item.title}
                                  </a>{" "}
                                  · {item.reason}
                                  <OfficialButton
                                    size="small"
                                    type="link"
                                    owner={account.owner}
                                    course={item.course}
                                    chapter={item.chapter}
                                    loadDirectory
                                  >
                                    用 WebUI 账号打开
                                  </OfficialButton>
                                </li>
                              ))}
                            </ul>
                          </details>
                        )}
                        <ul className="study-events">
                          {job.events
                            .slice(-10)
                            .reverse()
                            .map((s, i) => (
                              <li key={i}>{s}</li>
                            ))}
                        </ul>
                      </>
                    )}
                    <div className="study-actions">
                      <Space wrap>
                        {!active ? (
                          <Button
                            type="primary"
                            disabled={!ready || !keys.length || !profile}
                            loading={busy}
                            onClick={() => control("start")}
                          >
                            开始学习
                          </Button>
                        ) : (
                          <>
                            {job.state === "running" && (
                              <Button
                                onClick={() => control("pause")}
                                disabled={busy}
                              >
                                暂停
                              </Button>
                            )}
                            {["paused", "waiting"].includes(job.state) && (
                              <Button
                                type="primary"
                                disabled={busy}
                                onClick={() => control("resume")}
                              >
                                继续
                              </Button>
                            )}
                            {job.current && (
                              <Button
                                disabled={busy || job.state === "stopping"}
                                onClick={() => control("skip")}
                              >
                                跳过本章
                              </Button>
                            )}
                            <Button
                              danger
                              disabled={busy || job.state === "stopping"}
                              onClick={() => control("stop")}
                            >
                              停止
                            </Button>
                          </>
                        )}
                      </Space>
                    </div>
                  </>
                ),
              },
              {
                key: "onsite",
                label: "现场事项",
                children: (
                  <div className="study-onsite">
                    <h3>阅读、签到与验证</h3>
                    <p>
                      后台任务会继续处理下一章。需要本人操作的内容可在「待处理事项」里打开；链接使用当前浏览器的学习通账号。
                    </p>
                    <h3>学习时长与访问次数</h3>
                    <p>
                      音视频按播放器真实进度播放。需要重读的章节可以从课程目录再次打开，记录由学习通更新。
                    </p>
                    <OfficialButton owner={account.owner}>
                      打开学习通
                    </OfficialButton>
                  </div>
                ),
              },
            ]}
          />
        </section>
      </div>
      {edit && profile && (
        <StudySettings
          profile={profile}
          close={() => open(false)}
          saved={setProfile}
        />
      )}
    </>
  );
}
