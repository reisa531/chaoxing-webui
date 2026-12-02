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
import { Review } from "./Library";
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
function holdLabel(holds) {
  const count = holds.filter(
    (h) => h.needsAnswer ?? h.reason?.includes("保护字体，请在官方测验中作答"),
  ).length;
  if (count === holds.length) return "等待作答";
  return count ? "等待作答或平台确认" : "等待学习通确认";
}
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
  const [tab, setTab] = useState("queue");
  const idDetails = useRef(null);
  const idInput = useRef(null);
  const epoch = useRef(0);
  const attached = useRef(null);
  const single = keys.length === 1 ? keys[0] : null;
  const [from, startFrom] = useState(null);
  const directory = useLoad(
    (signal) =>
      single
        ? api("courses/" + single + "/chapters", undefined, signal)
        : Promise.resolve([]),
    [single],
  );

  const [activities, setActivities] = useState(null);
  const [ids, setIds] = useState("");
  const [reviewItem, showReview] = useState(null);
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
          if (
            v?.courses &&
            !terminal.includes(v.state) &&
            attached.current !== v.id
          ) {
            attached.current = v.id;
            select(v.courses);
            if (v.startChapter && v.courses.length === 1)
              startFrom({ course: v.courses[0], id: v.startChapter });
          }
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
  const selectedChapter =
    from?.course === single
      ? directory.data?.find((p) => p.id === from.id && !p.locked)
      : null;
  function settingsButton(label, tab, control) {
    return (
      <Button
        size="small"
        disabled={!profile}
        onClick={() => open({ tab, control })}
      >
        {label}
      </Button>
    );
  }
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
  async function readCheckins() {
    setBusy(true);
    fail(null);
    try {
      const list = await api("courses/" + single + "/checkins");
      setActivities({ key: single, list });
    } catch (e) {
      fail(e);
    } finally {
      setBusy(false);
    }
  }
  async function selectIds() {
    setBusy(true);
    fail(null);
    try {
      const r = await api("courses/select", { ids });
      select(r.courses);
    } catch (e) {
      fail(e);
    } finally {
      setBusy(false);
    }
  }
  async function control(op, lane) {
    const starting = op === "start" || op === "chapter";
    ++epoch.current;
    setBusy(true);
    fail(null);
    try {
      setJob(
        await api(
          starting
            ? op === "chapter"
              ? "study/chapter"
              : "study"
            : "study/" +
                job.id +
                "/" +
                (lane ? "lanes/" + lane.id + "/" : "") +
                op,
          starting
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
  const lanes = job?.lanes?.length
    ? job.lanes
    : job?.current &&
        (job.quiz || job.playback) &&
        !terminal.includes(job.state)
      ? [job]
      : [];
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
          onClick={() => open({ tab: "course" })}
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
          <details ref={idDetails}>
            <summary>按 CLI 课程 ID 选择</summary>
            <Space.Compact block>
              <Input
                ref={idInput}
                aria-label="课程 ID 列表"
                placeholder="多个 ID 用逗号分隔，或输入 all"
                disabled={!!active}
                value={ids}
                onChange={(e) => setIds(e.target.value)}
                onPressEnter={() =>
                  !active && !busy && ids.trim() && selectIds()
                }
              />
              <Button
                disabled={busy || !!active || !ids.trim()}
                onClick={selectIds}
              >
                选择
              </Button>
            </Space.Compact>
          </details>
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
                  <small>
                    {c.teacher} · ID {c.key.split("-")[0]}
                  </small>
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
            activeKey={tab}
            onChange={setTab}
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
                              ? holdLabel(job.holds)
                              : states[job.state]}
                          </Tag>
                        </div>
                        <p>
                          {job.engine === "cli" && "CLI 后台 · "}
                          {!job.total && !terminal.includes(job.state)
                            ? "正在读取章节目录"
                            : `已检查 ${done} / ${job.total} 个章节`}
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
                        {lanes.map((lane) => {
                          const m = lane.playback;
                          const q = lane.quiz;
                          const total = m?.duration || q?.total;
                          const position = m?.position ?? q?.queried;
                          const value = m
                            ? clock(m.position) +
                              (m.duration ? " / " + clock(m.duration) : "") +
                              (m.rate ? " · " + m.rate + "×" : "")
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
                              {lane.id !== job.id && (
                                <Button
                                  size="small"
                                  disabled={
                                    busy ||
                                    lane.strict ||
                                    job.state !== "running"
                                  }
                                  onClick={() => control("skip", lane)}
                                >
                                  跳过本章
                                </Button>
                              )}
                            </div>
                          );
                        })}
                        {job.holds?.map((h) => (
                          <Alert
                            key={h.course + "-" + h.chapter}
                            type="warning"
                            showIcon
                            title={holdLabel([h]) + " · " + h.title}
                            description={
                              <>
                                {h.reason} 每 30 秒自动核对。
                                {h.quiz && (
                                  <Button
                                    type="link"
                                    size="small"
                                    onClick={() => showReview(h)}
                                  >
                                    本章练习
                                  </Button>
                                )}
                                <OfficialButton
                                  size="small"
                                  type="link"
                                  owner={account.owner}
                                  course={h.course}
                                  view={h.quiz ? "quiz" : undefined}
                                  chapter={h.chapter}
                                  loadDirectory
                                >
                                  {h.quiz ? "在学习通作答" : "打开本章"}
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
                                    view={
                                      item.course && !item.chapter
                                        ? "activities"
                                        : undefined
                                    }
                                    loadDirectory
                                  >
                                    用 WebUI 账号打开
                                  </OfficialButton>
                                </li>
                              ))}
                            </ul>
                          </details>
                        )}
                        {!!job.diagnostics?.length && (
                          <details>
                            <summary>
                              详细日志（{job.diagnostics.length}）
                            </summary>
                            <ol className="study-events">
                              {job.diagnostics.map((d, i) => (
                                <li key={i}>
                                  {new Date(d.time * 1000).toLocaleTimeString()}{" "}
                                  {d.chapter && d.chapter + " · "}
                                  {d.message}
                                </li>
                              ))}
                            </ol>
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
                          <>
                            <Button
                              type="primary"
                              disabled={!ready || !keys.length || !profile}
                              loading={busy}
                              onClick={() => control("start")}
                            >
                              开始学习
                            </Button>
                            {selectedChapter && (
                              <Button
                                disabled={!ready || !profile}
                                loading={busy}
                                onClick={() => control("chapter")}
                              >
                                只运行所选章节
                              </Button>
                            )}
                          </>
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
                key: "cli",
                label: "CLI 功能",
                children: (
                  <dl className="cli-features">
                    {[
                      [
                        "登录和配置（-u、-p、--use-cookies、-c）",
                        "登录页支持手机号、密码或本机 Cookie。学习设置可导入 config.ini，也可选择其他 INI。",
                        settingsButton("导入 CLI 配置", "course", "import-cli"),
                      ],
                      [
                        "选课（-l、--list）",
                        "输入课程 ID，同课多个班级会一起选中；单独输入 all 或 * 可选择全部。点击开始学习才会启动。",
                        <Button
                          size="small"
                          disabled={!!active}
                          onClick={() => {
                            idDetails.current.open = true;
                            idInput.current.focus();
                          }}
                        >
                          按 ID 选课
                        </Button>,
                      ],
                      [
                        "音视频、倍速和并发（-s、-j）",
                        "学习设置 → 课程可选播放器倍速和同时学习的章节数。进度取自官方播放器。",
                        settingsButton(
                          "配置播放与并发",
                          "course",
                          "study-mode",
                        ),
                      ],
                      [
                        "未开放章节（-a、--retry-interval）",
                        "学习设置 → 课程可选等待、重试或跳过，并设置重试间隔。",
                        settingsButton(
                          "设置重试策略",
                          "course",
                          "study-notopen_action",
                        ),
                      ],
                      [
                        "测验和保护字体",
                        "已完成的测验可用题库填写练习。正式测验使用课程的暂存、提交和回执设置，待作答的保护字体测验在官网提交。",
                        <Space wrap>
                          {selectedChapter ? (
                            <Button
                              size="small"
                              onClick={() =>
                                showReview({
                                  course: single,
                                  chapter: selectedChapter.id,
                                  title: selectedChapter.title,
                                })
                              }
                            >
                              打开所选章节测验
                            </Button>
                          ) : (
                            <Button size="small" href="#courses">
                              选择章节测验
                            </Button>
                          )}
                          {single ? (
                            <Button
                              size="small"
                              disabled={busy}
                              onClick={() =>
                                editCourse(
                                  account.courses.find((c) => c.key === single),
                                )
                              }
                            >
                              本课程题库
                            </Button>
                          ) : (
                            settingsButton("默认题库", "bank")
                          )}
                        </Space>,
                      ],
                      [
                        "手动输入、错题重做",
                        "章节复习支持逐题和批量输入；播放器模式可配置使用官网重做按钮和最多重做次数。",
                        <Space wrap>
                          {settingsButton("设置手动输入", "bank")}
                          {settingsButton(
                            "设置错题重做",
                            "course",
                            profile?.settings.study.mode === "script"
                              ? "study-mode"
                              : "study-work_redo_enabled",
                          )}
                        </Space>,
                      ],
                      [
                        "文档、阅读和直播",
                        "从章节目录打开对应的官方内容。需要本人处理的任务会显示在任务页。",
                        <Button size="small" href="#courses">
                          打开课程目录
                        </Button>,
                      ],
                      [
                        "签到（--auto-sign）",
                        "开始前检查进行中的签到，并提示本人在学习通完成。",
                        <Button size="small" onClick={() => setTab("onsite")}>
                          查看签到活动
                        </Button>,
                      ],
                      [
                        "章节访问次数（-lc / --add-learning-count、-tc / --target-count）",
                        "可以从目录打开章节重读。按目标次数自动制造访问记录未接入。",
                        <Button size="small" href="#courses">
                          选择章节重读
                        </Button>,
                      ],
                      [
                        "通知、调试和帮助（-v、--debug、-h）",
                        "学习设置可配置通知和详细日志。运行记录保存章节结果，本页可查 CLI 选项对应的入口。",
                        <Space wrap>
                          {settingsButton("配置通知", "notice")}
                          {settingsButton(
                            "设置详细日志",
                            "course",
                            "study-verbose",
                          )}
                          <Button size="small" href="#runs">
                            运行记录
                          </Button>
                        </Space>,
                      ],
                    ].map(([key, value, controls]) => (
                      <div key={key}>
                        <dt>{key}</dt>
                        <dd>{value}</dd>
                        <dd>{controls}</dd>
                      </div>
                    ))}
                  </dl>
                ),
              },
              {
                key: "onsite",
                label: "现场事项",
                children: (
                  <div className="study-onsite">
                    <h3>课程签到</h3>
                    {single ? (
                      <>
                        <Space wrap>
                          <Button disabled={busy} onClick={readCheckins}>
                            查看进行中的签到
                          </Button>
                          <OfficialButton
                            owner={account.owner}
                            course={single}
                            view="activities"
                          >
                            打开官方课程活动
                          </OfficialButton>
                        </Space>
                        {activities?.key === single && (
                          <p>
                            {activities.list.length
                              ? activities.list.join("、")
                              : "当前没有进行中的签到。"}
                          </p>
                        )}
                      </>
                    ) : (
                      <p>选择一门课程可查看当前签到活动。</p>
                    )}
                    <h3>阅读与验证</h3>
                    <p>
                      普通队列会把需要本人操作的内容列在「待处理事项」。开启提交确认后，当前课程会等学习通确认再继续。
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
      {reviewItem && (
        <Review
          owner={account.owner}
          course={{ key: reviewItem.course }}
          chapter={{ id: reviewItem.chapter, title: reviewItem.title }}
          loadDirectory
          close={() => showReview(null)}
        />
      )}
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
          initialTab={edit.tab}
          initialControl={edit.control}
          profile={profile}
          close={() => open(false)}
          saved={(data) => {
            setProfile((prev) => ({ ...prev, ...data }));
            if (data.selectedCourses && !active) select(data.selectedCourses);
          }}
        />
      )}
    </>
  );
}
