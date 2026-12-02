import React, { lazy, Suspense, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import {
  App as AntApp,
  Button,
  ConfigProvider,
  Form,
  Input,
  Segmented,
  Spin,
} from "antd";
import zhCN from "antd/locale/zh_CN";
import {
  ArrowRightOutlined,
  BookOutlined,
  GithubOutlined,
  HistoryOutlined,
  LogoutOutlined,
  ReadOutlined,
  PlayCircleOutlined,
} from "@ant-design/icons";
import { api, OfficialButton, Problem } from "./shared";
const Library = lazy(() => import("./Library"));
const Study = lazy(() => import("./Study"));
const Runs = lazy(() => import("./Runs"));
import "antd/dist/reset.css";
import "./style.css";

const theme = {
  token: {
    colorPrimary: "#2b4c7e",
    colorText: "#202923",
    colorTextSecondary: "#625f58",
    colorBorder: "#dcd7cd",
    colorBgLayout: "#fbf9f5",
    borderRadius: 7,
    fontSize: 14,
    fontFamily: 'Inter, "Noto Sans CJK SC", system-ui, sans-serif',
  },
};

function Connect({ initial, onConnected }) {
  const [mode, setMode] = useState(initial.localLogin ? "local" : "password");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const [form] = Form.useForm();
  async function submit(values) {
    setBusy(true);
    setError(null);
    try {
      onConnected(await api("connect", { ...values, mode }));
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  }
  return (
    <section className="connect">
      <div className="welcome">
        <div className="book-art" aria-hidden="true">
          <i />
          <i />
          <i />
          <i />
          <i />
          <i />
          <i />
        </div>
        <h1>课程阅览室</h1>
        <p>
          查看课程目录，收藏常用课程，
          <br />
          随时回到章节测验继续复习。
        </p>
      </div>
      <div className="login-card">
        <h2>连接学习通</h2>
        <Segmented
          block
          value={mode}
          onChange={(v) => {
            setMode(v);
            setError(null);
          }}
          options={[
            { label: "手机号登录", value: "password" },
            { label: "本机登录状态", value: "local" },
          ]}
        />
        <Form
          layout="vertical"
          form={form}
          onFinish={submit}
          requiredMark={false}
        >
          {mode === "password" ? (
            <>
              <Form.Item
                name="phone"
                label="手机号"
                rules={[
                  { required: true, whitespace: true, message: "请输入手机号" },
                ]}
              >
                <Input
                  autoComplete="username"
                  inputMode="tel"
                  placeholder="学习通账号绑定的手机号"
                />
              </Form.Item>
              <Form.Item
                name="password"
                label="密码"
                rules={[{ required: true, message: "请输入密码" }]}
              >
                <Input.Password
                  autoComplete="current-password"
                  placeholder="输入学习通密码"
                />
              </Form.Item>
            </>
          ) : (
            <div className="local-info">
              <ReadOutlined />
              <p>
                {initial.localLogin
                  ? "已找到命令行保存的登录文件。连接后将读取此账号的课程目录。"
                  : "尚未找到命令行保存的登录文件。可以切换到手机号登录。"}
              </p>
            </div>
          )}
          <Problem error={error} />
          <Button
            block
            size="large"
            type="primary"
            htmlType="submit"
            loading={busy}
            disabled={mode === "local" && !initial.localLogin}
          >
            连接并读取课程 <ArrowRightOutlined />
          </Button>
        </Form>
      </div>
    </section>
  );
}

function App() {
  const readTab = () =>
    ["study", "runs"].includes(window.location.hash.slice(1))
      ? window.location.hash.slice(1)
      : "courses";
  const [tab, setTab] = useState(readTab);
  const [queuedCourse, setQueuedCourse] = useState(null);
  useEffect(() => {
    const update = () => setTab(readTab());
    window.addEventListener("hashchange", update);
    return () => window.removeEventListener("hashchange", update);
  }, []);
  function navigate(next) {
    window.location.hash = next;
    setTab(next);
  }
  function queueCourse(course) {
    setQueuedCourse(course.key);
    navigate("study");
  }
  const [current, setCurrent] = useState(null);
  const [error, setError] = useState(null);
  async function status() {
    setError(null);
    try {
      setCurrent(await api("session"));
    } catch (e) {
      setError(e);
    }
  }
  useEffect(() => {
    status();
  }, []);
  async function logout() {
    try {
      await api("logout", {});
      setCurrent(null);
      await status();
    } catch (e) {
      setError(e);
    }
  }
  return (
    <div className="shell">
      <header className="mast">
        <div className="brand">
          <span className="mark">
            <ReadOutlined />
          </span>
          <span>
            学习通 <b>WebUI</b>
          </span>
        </div>
        <nav aria-label="主导航">
          {[
            ["courses", "课程目录", <BookOutlined />],
            ["study", "学习任务", <PlayCircleOutlined />],
            ["runs", "运行记录", <HistoryOutlined />],
          ].map(([id, label, icon]) => (
            <button
              key={id}
              className={tab === id ? "active" : ""}
              aria-current={tab === id ? "page" : undefined}
              onClick={() => navigate(id)}
            >
              {icon}
              {label}
            </button>
          ))}
        </nav>
        <div className="mast-actions">
          <Button
            type="text"
            aria-label="GitHub 仓库"
            href="https://github.com/reisa531/chaoxing-webui"
            target="_blank"
            rel="noreferrer"
            icon={<GithubOutlined />}
          />
          {current?.connected && (
            <Button
              type="text"
              aria-label="断开账号"
              title="断开账号"
              icon={<LogoutOutlined />}
              onClick={logout}
            />
          )}
        </div>
      </header>
      <main>
        <Suspense fallback={<Spin />}>
          <Problem error={error} />
          {error && <Button onClick={status}>重试连接</Button>}
          {tab === "runs" ? (
            <Runs />
          ) : !current ? (
            !error && <Spin aria-label="读取登录状态" />
          ) : current.connected && tab === "study" ? (
            <Study
              key={current.owner}
              account={current}
              initialCourse={queuedCourse}
            />
          ) : current.connected ? (
            <Library
              key={current.owner}
              account={current}
              update={setCurrent}
              reconnect={status}
              queueCourse={queueCourse}
            />
          ) : (
            <Connect initial={current} onConnected={setCurrent} />
          )}
        </Suspense>
      </main>
      <footer>
        <span>
          <span className="local-dot" />
          本机工作区
        </span>
        {current?.connected ? (
          <OfficialButton owner={current.owner} type="link" size="small">
            学习通官网 ↗
          </OfficialButton>
        ) : current ? (
          <a href="https://i.chaoxing.com/" target="_blank" rel="noreferrer">
            学习通官网 ↗
          </a>
        ) : (
          <Button type="link" size="small" disabled>
            学习通官网 ↗
          </Button>
        )}
      </footer>
    </div>
  );
}

createRoot(document.getElementById("root")).render(
  <ConfigProvider
    locale={zhCN}
    theme={theme}
    button={{ autoInsertSpace: false }}
  >
    <AntApp>
      <App />
    </AntApp>
  </ConfigProvider>,
);
