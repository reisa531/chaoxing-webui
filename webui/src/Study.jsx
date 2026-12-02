import React, { useEffect, useRef, useState } from "react";
import {
  Alert,
  Button,
  Checkbox,
  Empty,
  Input,
  Progress,
  Select,
  Space,
  Spin,
  Tabs,
  Tag,
} from "antd";
import { PlayCircleOutlined, SettingOutlined } from "@ant-design/icons";
import { api, OfficialButton, Problem, useLoad } from "./shared";
import StudySettings, { banks } from "./StudySettings";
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
  const single = keys.length === 1 ? keys[0] : null;
  const [from, startFrom] = useState(null);
  const directory = useLoad(
    (signal) =>
      single
        ? api("courses/" + single + "/chapters", undefined, signal)
        : Promise.resolve([]),
    [single],
  );

  const [courseEditor, setCourseEditor] = useState(null);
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
  async function editCourse(course) {
    setBusy(true);
    fail(null);
    try {
      const data = await api("courses/" + course.key + "/quiz-settings");
      setCourseEditor({ course, data });
    } catch (e) {
      fail(e);
    } finally {
      setBusy(false);
    }
  }
  function quizSummary(key) {
    if (!profile) return "";
    const cfg = { ...profile.settings.tiku, ...profile.courseQuiz?.[key] };
    const names = cfg.provider
      .split(",")
      .filter(Boolean)
      .map((p) => banks[p] || p)
      .join(" → ");
    return (
      (names || "手动") +
      " · " +
      (cfg.submit === "true"
        ? "自动提交 ≥ " + Math.round(Number(cfg.cover_rate) * 100) + "%"
        : "手动提交")
    );
  }
  async function control(op, lane) {
    ++epoch.current;
    setBusy(true);
    fail(null);
    try {
      setJob(
        await api(
          op === "start"
            ? "study"
            : "study/" +
                job.id +
                "/" +
                (lane ? "lanes/" + lane.id + "/" : "") +
                op,
          op === "start"
            ? {
                courses: keys,
                ...(single && from?.course === single
                  ? { startChapter: from.id }
                  : {}),
              }
            : lane
              ? { current: lane.current }
              : {},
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
              <div key={c.key} className="study-course-row">
                <Checkbox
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
                <div className="course-quiz-summary">
                  <small>{quizSummary(c.key)}</small>
                  <Button
                    type="link"
                    size="small"
                    disabled={busy || !profile}
                    onClick={() => editCourse(c)}
                    aria-label={c.title + "的题库设置"}
                  >
                    题库设置
                  </Button>
                </div>
              </div>
            ))}
          </div>
          {single && !active && (
            <>
              <label htmlFor="start-chapter">起始章节</label>
              <Select
                id="start-chapter"
                aria-label="起始章节"
                allowClear
                showSearch
                optionFilterProp="label"
                placeholder="从课程目录开始"
                value={from?.course === single ? from.id : undefined}
                loading={directory.loading}
                options={(directory.data || [])
                  .filter((p) => !p.locked)
                  .map((p) => ({ value: p.id, label: p.title }))}
                onChange={(id) => startFrom(id ? { id, course: single } : null)}
              />
              <Problem error={directory.error} />
            </>
          )}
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
                            {job.state === "running" &&
                            job.holds?.length &&
                            (!job.lanes?.length ||
                              job.holds.length === job.lanes.length)
                              ? "等待学习通确认"
                              : states[job.state]}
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
                        {(job.lanes || []).map((lane) => {
                          const m = lane.playback;
                          const q = lane.quiz;
                          const total = m?.duration || q?.total;
                          const position = m?.position ?? q?.queried;
                          const value = m
                            ? clock(m.position) +
                              (m.duration ? " / " + clock(m.duration) : "")
                            : q
                              ? q.queried + " / " + q.total + " 题"
                              : null;
                          return (
                            <div key={lane.id} className="study-lane">
                              <strong>{lane.current}</strong>
                              <div className="lane-status">
                                <span>
                                  {job.state === "paused"
                                    ? "已暂停"
                                    : m
                                      ? m.buffering
                                        ? "缓冲中"
                                        : "播放中"
                                      : lane.detail}
                                </span>
                                <span>{value}</span>
                              </div>
                              {total > 0 && (
                                <Progress
                                  aria-label={lane.current}
                                  percent={Math.min(
                                    100,
                                    Math.floor((100 * position) / total),
                                  )}
                                  size="small"
                                />
                              )}
                              <Button
                                size="small"
                                disabled={
                                  busy || lane.strict || job.state !== "running"
                                }
                                onClick={() => control("skip", lane)}
                              >
                                跳过本章
                              </Button>
                            </div>
                          );
                        })}
                        {job.holds?.map((h) => (
                          <Alert
                            key={h.course + "-" + h.chapter}
                            type="warning"
                            showIcon
                            title={"等待学习通确认 · " + h.title}
                            description={
                              <>
                                {h.reason} 每 30 秒自动核对。
                                <OfficialButton
                                  size="small"
                                  type="link"
                                  owner={account.owner}
                                  course={h.course}
                                  chapter={h.chapter}
                                  loadDirectory
                                >
                                  打开本章
                                </OfficialButton>
                              </>
                            }
                          />
                        ))}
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
                            {job.current && !job.strict && (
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
      {courseEditor && (
        <StudySettings
          profile={courseEditor.data}
          course={courseEditor.course}
          close={() => setCourseEditor(null)}
          saved={(data) => {
            setProfile((prev) => {
              const courseQuiz = { ...prev.courseQuiz };
              if (data.overridden) {
                const { provider, cover_rate, submit } = data.settings.tiku;
                courseQuiz[courseEditor.course.key] = {
                  provider,
                  cover_rate,
                  submit,
                };
              } else delete courseQuiz[courseEditor.course.key];
              return { ...prev, courseQuiz };
            });
            api("study/settings").then(setProfile).catch(fail);
          }}
        />
      )}
      {edit && profile && (
        <StudySettings
          profile={profile}
          close={() => open(false)}
          saved={(data) => setProfile((prev) => ({ ...prev, ...data }))}
        />
      )}
    </>
  );
}
