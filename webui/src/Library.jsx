import React, { useState } from "react";
import {
  Alert,
  AutoComplete,
  Button,
  Checkbox,
  Empty,
  Input,
  Modal,
  Radio,
  Segmented,
  Select,
  Spin,
  Tag,
} from "antd";
import {
  ArrowLeftOutlined,
  BookOutlined,
  ExportOutlined,
  FolderOpenOutlined,
  LockOutlined,
  ReloadOutlined,
  SearchOutlined,
  StarFilled,
  StarOutlined,
} from "@ant-design/icons";
import { api, OfficialButton, Problem, useLoad, useSaved } from "./shared";

const types = {
  single: "单选题",
  multiple: "多选题",
  judgement: "判断题",
  completion: "填空题",
  shortanswer: "简答题",
};
function Review({ course, chapter, owner, close }) {
  const [revision, reload] = useState(0);
  const result = useLoad(
    (signal) =>
      api(
        "courses/" + course.key + "/chapters/" + chapter.id + "/review",
        undefined,
        signal,
      ),
    [revision],
  );
  const [answers, save, failed] = useSaved(
    "cx:practice:" + owner + ":" + course.key + ":" + chapter.id,
  );
  const prefs = useLoad(
    (signal) => api("study/settings", undefined, signal),
    [],
  );
  const [bulk, setBulk] = useState("");
  const [manualOpen, showManual] = useState(null);
  const [bankBusy, bankLoading] = useState(false);
  const [note, say] = useState("");
  const [lookupError, lookupFailed] = useState(null);
  async function suggest() {
    bankLoading(true);
    lookupFailed(null);
    try {
      const out = await api(
        "courses/" + course.key + "/chapters/" + chapter.id + "/suggestions",
        {},
      );
      let count = 0;
      save((current) => {
        const next = { ...current };
        for (const [id, value] of Object.entries(out.answers))
          if (!next[id]?.length) {
            next[id] = value;
            count++;
          }
        return next;
      });
      say("题库填入 " + count + " / " + out.total + " 题");
    } catch (e) {
      lookupFailed(e);
    } finally {
      bankLoading(false);
    }
  }
  function applyBulk() {
    const separator = prefs.data?.settings.tiku.manual_mode_separator || ";";
    const parts = bulk.split(
      separator === "newline" || separator === "\\n"
        ? /\r?\n/
        : separator === "space"
          ? /\s+/
          : separator,
    );
    const next = { ...answers };
    let used = 0;
    for (const [i, q] of (result.data?.questions || []).entries()) {
      const val = parts[i]?.trim();
      if (!val) continue;
      const options = q.options.length
        ? q.options
        : q.type === "judgement"
          ? ["正确", "错误"]
          : [];
      if (options.length) {
        const selections =
          q.type === "multiple" && /^[a-z]+$/i.test(val)
            ? val.split("")
            : val.split("|");
        const chosen = selections.map(
          (s) =>
            options.find((v) => v === s.trim()) ??
            (/^[a-z]$/i.test(s.trim())
              ? options[s.trim().toUpperCase().charCodeAt(0) - 65]
              : undefined),
        );
        if (
          chosen.includes(undefined) ||
          (q.type !== "multiple" && chosen.length !== 1)
        )
          continue;
        next[q.id] = q.type === "multiple" ? chosen : chosen[0];
      } else next[q.id] = val;
      used++;
    }
    save(next);
    say("批量填入 " + used + " 题");
  }
  return (
    <Modal
      open
      width={720}
      title="章节测验复习"
      onCancel={close}
      footer={<Button onClick={close}>返回目录</Button>}
    >
      <div className="review-head">
        <strong>{chapter.title}</strong>
        <OfficialButton
          type="link"
          owner={owner}
          course={course.key}
          chapter={chapter.id}
        >
          查看原题 ↗
        </OfficialButton>
      </div>
      <p className="muted">练习答案仅保存在这个浏览器。</p>
      {!!result.data?.questions.length && (
        <>
          <div className="practice-tools">
            <Button loading={bankBusy} onClick={suggest}>
              题库自动填写
            </Button>
            <Button
              onClick={() =>
                showManual(
                  !(
                    manualOpen ??
                    prefs.data?.settings.tiku.manual_mode_default === "batch"
                  ),
                )
              }
            >
              批量输入
            </Button>
          </div>
          {(manualOpen ??
            prefs.data?.settings.tiku.manual_mode_default === "batch") && (
            <div className="practice-bulk">
              <Input.TextArea
                aria-label="批量练习答案"
                placeholder={
                  "按题号顺序输入，分隔符：" +
                  (prefs.data?.settings.tiku.manual_mode_separator || ";")
                }
                value={bulk}
                onChange={(e) => setBulk(e.target.value)}
              />
              <Button disabled={!bulk.trim()} onClick={applyBulk}>
                填入练习
              </Button>
            </div>
          )}
          {note && <p role="status">{note}</p>}
          <Problem error={lookupError} />
        </>
      )}
      {result.loading && <Spin aria-label="读取章节测验" />}
      <Problem error={result.error} />
      {result.error && (
        <Button onClick={() => reload(revision + 1)}>重新读取</Button>
      )}
      {!!result.data?.unavailable && (
        <Alert type="info" showIcon title="部分测验请在学习通原页面查看。" />
      )}
      {result.data?.questions.length === 0 && (
        <Empty description="此章节没有可读取的测验题目" />
      )}
      {failed && (
        <Alert
          type="warning"
          title="浏览器存储不可用，本次答案仅在当前窗口保留。"
        />
      )}
      {result.data?.questions.map((q, i) => {
        const set = (value) => save({ ...answers, [q.id]: value });
        const options = q.options.length
          ? q.options
          : q.type === "judgement"
            ? ["正确", "错误"]
            : [];
        return (
          <fieldset className="question" key={q.id}>
            <legend>
              {i + 1}. {q.title}
            </legend>
            <Tag>{types[q.type] || "练习题"}</Tag>
            {options.length && q.type === "multiple" ? (
              <Checkbox.Group
                value={answers[q.id] || []}
                onChange={set}
                options={options}
              />
            ) : options.length && ["single", "judgement"].includes(q.type) ? (
              <Radio.Group
                value={answers[q.id]}
                onChange={(e) => set(e.target.value)}
                options={options}
              />
            ) : (
              <Input.TextArea
                aria-label={"第 " + (i + 1) + " 题练习答案"}
                autoSize={{ minRows: 2, maxRows: 6 }}
                value={answers[q.id] || ""}
                placeholder="写下你的练习答案"
                onChange={(e) => set(e.target.value)}
              />
            )}
          </fieldset>
        );
      })}
    </Modal>
  );
}

function Contents({
  course,
  owner,
  group,
  edit,
  back,
  reconnect,
  queueCourse,
}) {
  const [revision, reload] = useState(0);
  const [chapter, setChapter] = useState(null);
  const result = useLoad(
    (signal) => api("courses/" + course.key + "/chapters", undefined, signal),
    [course.key, revision],
  );
  return (
    <section className="panel detail">
      <Button
        type="text"
        className="back"
        icon={<ArrowLeftOutlined />}
        onClick={back}
      >
        课程列表
      </Button>
      <div className="detail-heading">
        <div>
          <div className="overline">课程详情</div>
          <h2>{course.title}</h2>
          <p>{course.teacher}</p>
        </div>
        <div className="practice-tools">
          <Button onClick={() => queueCourse(course)}>学习本课</Button>
          <Button
            title="管理收藏"
            aria-label="管理收藏"
            icon={group ? <StarFilled /> : <StarOutlined />}
            onClick={edit}
          />
        </div>
      </div>
      {course.description && (
        <p className="description">{course.description}</p>
      )}
      <div className="section-heading">
        <h3>章节目录 {result.data && <small>{result.data.length}</small>}</h3>
        <Button
          size="small"
          type="text"
          aria-label="刷新章节"
          icon={<ReloadOutlined />}
          loading={result.loading}
          onClick={() => reload(revision + 1)}
        />
      </div>
      {result.loading && <Spin />}
      <Problem error={result.error} />
      {result.error?.status === 401 && (
        <Button onClick={reconnect}>重新连接</Button>
      )}
      {result.data?.length === 0 && <Empty description="课程目录中没有章节" />}
      <ol className="chapters">
        {result.data?.map((p) => (
          <li key={p.id}>
            <div className="chapter-name">
              {p.locked ? <LockOutlined /> : <BookOutlined />}
              <div>
                <strong>{p.title}</strong>
                <div className={"status " + (p.visited ? "visited" : "")}>
                  {p.locked ? "待解锁" : p.visited ? "平台已标记" : "未标记"}
                </div>
              </div>
            </div>
            {!p.locked && (
              <div className="chapter-actions">
                <Button size="small" onClick={() => setChapter(p)}>
                  复习测验
                </Button>
                <OfficialButton
                  size="small"
                  type="text"
                  aria-label={"在学习通打开 " + p.title}
                  icon={<ExportOutlined />}
                  owner={owner}
                  course={course.key}
                  chapter={p.id}
                />
              </div>
            )}
          </li>
        ))}
      </ol>
      {chapter && (
        <Review
          key={chapter.id}
          course={course}
          chapter={chapter}
          owner={owner}
          close={() => setChapter(null)}
        />
      )}
    </section>
  );
}

export default function Library({ account, update, reconnect, queueCourse }) {
  const [query, search] = useState("");
  const [version, setVersion] = useState(0);
  const [view, setView] = useState("全部课程");
  const [group, filter] = useState("");
  const [folders, save, failed] = useSaved("cx:folders:" + account.owner);
  const [selected, select] = useState(null);
  const [editing, setEditing] = useState(null);
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const groups = [
    ...new Set(account.courses.map((c) => folders[c.key]).filter(Boolean)),
  ].sort();
  const visible = account.courses.filter(
    (c) =>
      (view === "全部课程" ||
        (folders[c.key] && (!group || folders[c.key] === group))) &&
      (c.title + " " + c.teacher)
        .toLowerCase()
        .includes(query.trim().toLowerCase()),
  );
  const course = visible.find((c) => c.key === selected) || visible[0];
  async function refresh() {
    setBusy(true);
    setError(null);
    try {
      update(await api("courses/refresh", {}));
      setVersion((n) => n + 1);
    } catch (e) {
      setError(e);
      if (e.status === 401) reconnect();
    } finally {
      setBusy(false);
    }
  }
  function edit(c) {
    setName(folders[c.key] || "我的收藏");
    setEditing(c);
  }
  function store(remove = false) {
    const next = { ...folders };
    if (remove) delete next[editing.key];
    else if (name.trim()) next[editing.key] = name.trim();
    else return;
    save(next);
    filter("");
    setEditing(null);
  }
  return (
    <>
      <div className="page-title">
        <div>
          <h1>我的课程</h1>
          <p>
            {account.courses.length} 门课程 ·{" "}
            {account.courses.filter((c) => folders[c.key]).length} 门已收藏
          </p>
        </div>
        <Button icon={<ReloadOutlined />} loading={busy} onClick={refresh}>
          刷新课程
        </Button>
      </div>
      <Problem error={error} />
      {failed && (
        <Alert type="warning" title="浏览器未能保存收藏，请检查存储权限。" />
      )}
      <div
        className={"workspace " + (selected && course ? "mobile-detail" : "")}
      >
        <section className="panel catalog">
          <div className="catalog-tools">
            <Input
              allowClear
              prefix={<SearchOutlined />}
              value={query}
              onChange={(e) => search(e.target.value)}
              aria-label="搜索课程或教师"
              placeholder="搜索课程或教师"
            />
            <Segmented
              block
              options={["全部课程", "我的收藏"]}
              value={view}
              onChange={(v) => {
                setView(v);
                select(null);
              }}
            />
            {view === "我的收藏" && groups.length > 0 && (
              <Select
                aria-label="筛选收藏夹"
                value={group}
                onChange={filter}
                options={[
                  { value: "", label: "所有收藏夹" },
                  ...groups.map((v) => ({ value: v, label: v })),
                ]}
              />
            )}
          </div>
          <ul className="courses">
            {visible.map((c) => (
              <li key={c.key} className={course?.key === c.key ? "chosen" : ""}>
                <button className="course-pick" onClick={() => select(c.key)}>
                  <strong>{c.title}</strong>
                  <span>
                    {c.teacher || "未提供授课教师"}
                    {folders[c.key] && " · " + folders[c.key]}
                  </span>
                </button>
                <Button
                  type="text"
                  title="选择收藏夹"
                  aria-label={"收藏 " + c.title}
                  icon={folders[c.key] ? <StarFilled /> : <StarOutlined />}
                  onClick={() => edit(c)}
                />
              </li>
            ))}
          </ul>
          {!visible.length && (
            <Empty
              image={Empty.PRESENTED_IMAGE_SIMPLE}
              description={
                query
                  ? "没有匹配的课程"
                  : view === "我的收藏"
                    ? "还没有收藏课程"
                    : "当前账号没有可显示的课程"
              }
            />
          )}
        </section>
        {course ? (
          <Contents
            key={course.key + ":" + version}
            course={course}
            owner={account.owner}
            group={folders[course.key]}
            edit={() => edit(course)}
            back={() => select(null)}
            reconnect={reconnect}
            queueCourse={queueCourse}
          />
        ) : (
          <section className="panel detail empty-detail">
            <FolderOpenOutlined />
            <p>选中课程后可查看章节目录</p>
          </section>
        )}
      </div>
      <Modal
        open={!!editing}
        title="整理课程收藏"
        onCancel={() => setEditing(null)}
        footer={
          <>
            {folders[editing?.key] && (
              <Button danger onClick={() => store(true)}>
                移出收藏
              </Button>
            )}
            <Button onClick={() => setEditing(null)}>取消</Button>
            <Button
              type="primary"
              disabled={!name.trim()}
              onClick={() => store()}
            >
              保存收藏
            </Button>
          </>
        }
      >
        <p>{editing?.title}</p>
        <label htmlFor="folder">收藏夹</label>
        <AutoComplete
          id="folder"
          className="full"
          value={name}
          maxLength={60}
          onChange={setName}
          options={groups.map((value) => ({ value }))}
          placeholder="选择或新建收藏夹"
        />
      </Modal>
    </>
  );
}
