import React, { useEffect, useRef, useState } from "react";
import {
  Alert,
  AutoComplete,
  Button,
  Drawer,
  Form,
  Input,
  InputNumber,
  Select,
  Space,
  Switch,
  Tabs,
} from "antd";
import { api, Problem, useLoad } from "./shared";

const names = {
  verbose: "记录详细任务日志",
  notify_background: "后台任务结束或出错时也发送通知",
  mode: "学习模式",
  speed: "播放器提供的播放速度",
  jobs: "并行读取课程目录数",
  chapter_workers: "同时学习的章节数",
  notopen_action: "未开放章节",
  retry_interval: "重试间隔（秒）",
  work_redo_enabled: "允许用原页面的重做按钮重做错题",
  work_max_retries: "最多重做次数",
  check_sign: "开始前检查进行中的签到",
  media: "播放课程音视频",
  quiz: "处理章节测验",
  check_llm_connection: "启动时检查模型连接",
  submit: "达到覆盖率后提交",
  wait_for_receipt: "学习通确认完成后再进入本课下一章",
  cover_rate: "提交所需覆盖率（0–1）",
  delay: "题目查询间隔（秒）",
  tokens: "题库 Token（多个用逗号分隔）",
  likeapi_search: "联网搜索",
  likeapi_vision: "图片识别",
  likeapi_model: "LIKE 模型",
  likeapi_retry: "查询失败后重试",
  likeapi_retry_times: "最多查询重试次数",
  url: "服务地址",
  go_authorization: "GO 题库 Token",
  go_min_interval: "GO 最小查询间隔（秒）",
  go_retry_times: "GO 重试次数",
  go_retry_backoff: "GO 重试退避系数",
  endpoint: "兼容 OpenAI 的 API 地址",
  key: "模型 API Key",
  model: "模型名称",
  min_interval_seconds: "模型调用间隔（秒）",
  http_proxy: "模型请求代理",
  siliconflow_key: "硅基流动 API Key",
  siliconflow_model: "硅基流动模型",
  siliconflow_endpoint: "硅基流动 API 地址",
  manual_mode_default: "手动练习输入方式",
  manual_mode_separator: "批量输入分隔符",
  true_list: "判断题正确答案别名",
  false_list: "判断题错误答案别名",
  tg_chat_id: "Telegram 会话 ID",
};
const nums = {
  speed: [1, 2, 0.25],
  jobs: [1, 8, 1],
  chapter_workers: [1, 8, 1],
  retry_interval: [0, 60, 1],
  work_max_retries: [0, 10, 1],
  cover_rate: [0, 1, 0.05],
  delay: [0, 60, 0.1],
  go_min_interval: [0, 60, 0.1],
  go_retry_times: [0, 10, 1],
  go_retry_backoff: [1, 10, 0.1],
  min_interval_seconds: [0, 120, 1],
  likeapi_retry_times: [0, 10, 1],
};
const bools = new Set([
  "verbose",
  "notify_background",
  "media",
  "quiz",
  "work_redo_enabled",
  "check_sign",
  "check_llm_connection",
  "submit",
  "wait_for_receipt",
  "likeapi_search",
  "likeapi_vision",
  "likeapi_retry",
]);
const secrets = new Set([
  "tokens",
  "key",
  "siliconflow_key",
  "go_authorization",
  "url",
  "http_proxy",
  "tg_chat_id",
]);
export const banks = {
  GitHubWeBan: "GitHub 安全微伴题库",
  TikuManual: "手动输入",
  TikuYanxi: "言溪题库",
  TikuGo: "GO 题库",
  TikuLike: "LIKE 知识库",
  TikuAdapter: "自建题库",
  AI: "兼容 OpenAI 的模型",
  SiliconFlow: "硅基流动",
};
const choices = {
  mode: {
    quiet: "静默后台（自动播放和测验）",
    script: "纯脚本（无需浏览器进程）",
    desktop: "桌面播放器（Chromium）",
  },
  notopen_action: {
    ask: "等待我处理",
    retry: "重新读取三次后等待",
    continue: "跳过",
  },
  manual_mode_default: { single: "逐题填写", batch: "批量填写" },
  manual_mode_separator: {
    ";": "分号",
    ",": "逗号",
    space: "空格",
    newline: "换行",
  },
};
const asOptions = (obj) =>
  Object.entries(obj).map(([value, label]) => ({ value, label }));

const modelInputs = {
  AI: ["endpoint", "key", "http_proxy"],
  SiliconFlow: ["siliconflow_endpoint", "siliconflow_key"],
};

function ModelField({
  provider,
  path,
  draft,
  revision,
  value,
  onChange,
  ...inputProps
}) {
  const input = useRef(null);
  const request = useRef(null);
  const [models, setModels] = useState(null);
  const [search, setSearch] = useState("");
  const [open, setOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [address, key, proxy] = modelInputs[provider].map(
    (name) => draft?.[name],
  );
  useEffect(() => {
    setModels(null);
    setOpen(false);
    setError("");
    setSearch("");
    setLoading(false);
    return () => request.current?.abort();
  }, [path, provider, address, key, proxy, revision]);

  async function fetchModels() {
    request.current?.abort();
    const ctl = new AbortController();
    request.current = ctl;
    setLoading(true);
    setError("");
    try {
      const connection = Object.fromEntries(
        modelInputs[provider]
          .filter((name) => draft?.[name] !== undefined)
          .map((name) => [name, draft[name]]),
      );
      const data = await api(
        path + "?models=" + provider,
        connection,
        ctl.signal,
      );
      if (ctl.signal.aborted) return;
      setModels(data.models);
      setSearch("");
      input.current?.focus();
      setOpen(data.models.length > 0);
    } catch (e) {
      if (!ctl.signal.aborted) {
        setModels(null);
        setError(e.message);
      }
    } finally {
      if (!ctl.signal.aborted) setLoading(false);
    }
  }
  const options = (models || [])
    .filter((id) => id.toLowerCase().includes(search.toLowerCase()))
    .map((value) => ({ value }));
  return (
    <>
      <div className="model-picker">
        <AutoComplete
          {...inputProps}
          ref={input}
          value={value}
          options={options}
          open={open}
          placeholder="选择模型或输入模型 ID"
          onChange={onChange}
          onSearch={setSearch}
          onSelect={() => setSearch("")}
          onOpenChange={(next) => {
            setOpen(next);
            if (!next) setSearch("");
          }}
        />
        <Button
          onClick={fetchModels}
          loading={loading}
          aria-label={banks[provider] + "获取模型列表"}
        >
          获取模型列表
        </Button>
      </div>
      <div role="status" className="model-result">
        {error ||
          (models &&
            (models.length
              ? "已获取 " + models.length + " 个模型"
              : "服务返回了空列表，可手动输入模型 ID。"))}
      </div>
    </>
  );
}

export default function StudySettings({
  profile,
  close,
  saved,
  course,
  initialTab,
  initialControl,
}) {
  const [cfg, set] = useState(profile.settings);
  const [changes, change] = useState({});
  const [error, setError] = useState(null),
    [busy, setBusy] = useState(false);
  const discoveryPath = course
    ? "courses/" + course.key + "/providers"
    : "study/providers";
  const [revision, refresh] = useState(0);
  const discovery = useLoad(
    (signal) => api(discoveryPath, undefined, signal),
    [discoveryPath, revision],
  );
  function update(section, key, v) {
    const value = String(v);
    set((prev) => ({ ...prev, [section]: { ...prev[section], [key]: value } }));
    change((prev) => ({
      ...prev,
      [section]: { ...prev[section], [key]: value },
    }));
  }
  const picker = useRef(null);
  const [importMessage, setImportMessage] = useState("");
  async function importCli(file) {
    setImportMessage("");
    setBusy(true);
    setError(null);
    try {
      const result = await api(
        "study/settings/import",
        file ? { content: await file.text() } : {},
      );
      saved(result);
      set(result.settings);
      change({});
      refresh((v) => v + 1);
      setImportMessage(
        [
          "已导入并保存" + (file ? " " + file.name : " config.ini") + "。",
          ...(result.importNotes || []),
        ].join(" "),
      );
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  }
  async function commit() {
    setBusy(true);
    setError(null);
    try {
      saved(
        await api(
          course
            ? "courses/" + course.key + "/quiz-settings"
            : "study/settings",
          changes,
        ),
      );
      close();
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  }
  function field(section, key) {
    const v = cfg[section][key],
      id = section + "-" + key,
      label =
        key === "media" && cfg.study.mode === "script"
          ? "记录待播放音视频"
          : names[key];
    const props = { id, "aria-label": label },
      put = (x) => update(section, key, x);
    let control;
    if (bools.has(key))
      control = <Switch {...props} checked={v === "true"} onChange={put} />;
    else if (nums[key]) {
      const [min, max, step] = nums[key];
      control = (
        <InputNumber
          {...props}
          value={v === "" ? null : Number(v)}
          min={min}
          max={max}
          step={step}
          onChange={(n) => put(n ?? "")}
        />
      );
    } else if (choices[key])
      control = (
        <Select
          {...props}
          value={v}
          options={asOptions(choices[key])}
          onChange={put}
        />
      );
    else if (key === "model" || key === "siliconflow_model")
      control = (
        <ModelField
          {...props}
          provider={key === "model" ? "AI" : "SiliconFlow"}
          path={discoveryPath}
          draft={changes.tiku}
          revision={revision}
          value={v}
          onChange={put}
        />
      );
    else if (secrets.has(key))
      control = (
        <Space.Compact block>
          <Input.Password
            {...props}
            autoComplete="new-password"
            value={v}
            placeholder={
              profile.saved.includes(section + "." + key) &&
              changes[section]?.[key] === undefined
                ? "已保存，留空保留"
                : "输入后保存到本机"
            }
            onChange={(e) => put(e.target.value)}
          />
          <Button aria-label={"清除" + label} onClick={() => put("")}>
            清除
          </Button>
        </Space.Compact>
      );
    else
      control = (
        <Input {...props} value={v} onChange={(e) => put(e.target.value)} />
      );
    return (
      <Form.Item key={section + key} label={label} htmlFor={id}>
        {control}
      </Form.Item>
    );
  }
  const pick = cfg.tiku.provider.split(",").filter(Boolean);
  const fields = (s, ks) => ks.map((k) => field(s, k));
  const providerFields = [
    ["TikuYanxi TikuLike", ["tokens"]],
    [
      "TikuLike",
      [
        "likeapi_model",
        "likeapi_vision",
        "likeapi_search",
        "likeapi_retry",
        "likeapi_retry_times",
      ],
    ],
    ["TikuAdapter", ["url"]],
    [
      "TikuGo",
      [
        "go_authorization",
        "go_min_interval",
        "go_retry_times",
        "go_retry_backoff",
      ],
    ],
    ["AI", ["endpoint", "key", "http_proxy", "model"]],
    [
      "SiliconFlow",
      ["siliconflow_endpoint", "siliconflow_key", "siliconflow_model"],
    ],
    ["AI SiliconFlow", ["min_interval_seconds", "check_llm_connection"]],
    ["TikuManual", ["manual_mode_default", "manual_mode_separator"]],
  ];
  return (
    <Drawer
      afterOpenChange={(visible) => {
        if (visible && initialControl)
          document.getElementById(initialControl)?.focus();
      }}
      open
      title={course ? course.title + " · 题库与测验" : "学习设置"}
      onClose={close}
      size="large"
      footer={
        <div className="study-foot">
          {course ? (
            <Button
              disabled={busy || !profile.overridden}
              onClick={async () => {
                setBusy(true);
                try {
                  saved(
                    await api("courses/" + course.key + "/quiz-settings", {
                      inherit: true,
                    }),
                  );
                  close();
                } catch (e) {
                  setError(e);
                } finally {
                  setBusy(false);
                }
              }}
            >
              恢复账号默认设置
            </Button>
          ) : (
            <Space wrap>
              <Button disabled={busy} onClick={() => importCli()}>
                从 CLI 导入并保存
              </Button>
              <Button
                id="import-cli"
                disabled={busy}
                onClick={() => picker.current?.click()}
              >
                选择 INI 文件
              </Button>
              <input
                type="file"
                accept=".ini"
                hidden
                ref={picker}
                aria-label="CLI 配置文件"
                onChange={(e) => {
                  const file = e.target.files?.[0];
                  e.target.value = "";
                  if (file) importCli(file);
                }}
              />
            </Space>
          )}
          <Button onClick={close}>取消</Button>
          <Button loading={busy} type="primary" onClick={commit}>
            保存设置
          </Button>
        </div>
      }
    >
      <Problem error={error} />
      {importMessage && (
        <Alert role="status" showIcon type="success" title={importMessage} />
      )}
      <Form layout="vertical">
        <Tabs
          defaultActiveKey={course ? "bank" : initialTab || "course"}
          items={[
            {
              key: "course",
              label: "课程",
              children: fields("study", [
                "mode",
                "media",
                "quiz",
                ...(cfg.study.mode !== "script" ? ["speed"] : []),
                ...(cfg.study.mode !== "desktop" ? ["chapter_workers"] : []),
                "jobs",
                "notopen_action",
                "retry_interval",
                "check_sign",
                "verbose",
                ...(cfg.study.mode !== "script"
                  ? ["work_redo_enabled", "work_max_retries"]
                  : []),
              ]),
            },
            {
              key: "bank",
              label: "题库与测验",
              children: (
                <>
                  <Form.Item label="题库顺序（按选择顺序回退）">
                    <Select
                      aria-label="题库顺序"
                      mode="multiple"
                      value={pick}
                      options={asOptions(banks)}
                      onChange={(v) => update("tiku", "provider", v.join(","))}
                    />
                  </Form.Item>
                  {pick.includes("GitHubWeBan") && (
                    <p>
                      安全微伴公开题库 · 本机匹配题干、题型和选项。
                      <a
                        href="https://github.com/hangone/WeBan/blob/e907e6150f374fddde44baed558c23c746f70891/answer/answer.json"
                        target="_blank"
                        rel="noreferrer"
                      >
                        查看数据来源
                      </a>
                    </p>
                  )}
                  <div className="provider-discovery">
                    <div className="section-heading">
                      <strong>自动检测</strong>
                      <Button
                        size="small"
                        loading={discovery.loading}
                        onClick={() => refresh((v) => v + 1)}
                      >
                        重新检测
                      </Button>
                    </div>
                    <Problem error={discovery.error} />
                    {discovery.data && (
                      <>
                        {Object.entries(discovery.data.sources)
                          .filter(
                            ([name, info]) =>
                              pick.includes(name) ||
                              info.status === "verified" ||
                              info.status === "configured",
                          )
                          .map(([name, info]) => (
                            <p key={name}>
                              {banks[name]} ·{" "}
                              {info.status === "missing"
                                ? "待保存：" +
                                  info.missing.map((k) => names[k]).join("、")
                                : {
                                    configured: "已保存所需字段",
                                    verified: "本机文件校验通过",
                                    invalid: "文件校验失败",
                                    download: "首次使用时下载",
                                    manual: "人工输入",
                                  }[info.status]}
                            </p>
                          ))}
                      </>
                    )}
                  </div>
                  {providerFields
                    .filter(([list]) =>
                      pick.some((p) => list.split(" ").includes(p)),
                    )
                    .map(([, ks]) => fields("tiku", ks))}
                  {fields("tiku", [
                    "submit",
                    ...(cfg.tiku.submit === "true" ? ["wait_for_receipt"] : []),
                    "cover_rate",
                    "delay",
                    "true_list",
                    "false_list",
                  ])}
                  {pick.some(
                    (p) => !["TikuManual", "GitHubWeBan"].includes(p),
                  ) && (
                    <Alert
                      type="info"
                      showIcon
                      title="配置外部题库后，查询时会把题目和选项发给所选服务。"
                    />
                  )}
                </>
              ),
            },
            {
              key: "notice",
              label: "通知",
              children: (
                <>
                  <Form.Item label="任务结束或出错时的通知服务">
                    <Select
                      aria-label="通知服务"
                      value={cfg.notification.provider}
                      options={asOptions({
                        "": "关闭",
                        ServerChan: "Server 酱",
                        Qmsg: "Qmsg 酱",
                        Bark: "Bark",
                        Telegram: "Telegram",
                      })}
                      onChange={(v) => update("notification", "provider", v)}
                    />
                  </Form.Item>
                  {cfg.notification.provider &&
                    field("study", "notify_background")}
                  {cfg.notification.provider && field("notification", "url")}
                  {cfg.notification.provider === "Telegram" &&
                    field("notification", "tg_chat_id")}
                </>
              ),
            },
          ].filter((item) => !course || item.key === "bank")}
        />
      </Form>
    </Drawer>
  );
}
