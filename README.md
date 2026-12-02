# Chaoxing WebUI

Browse your Chaoxing courses and chapters in a local Ant Design workspace. Sign in with your phone and password or connect an existing CLI session. Organize courses into named collections and practice chapter quizzes with answers saved in your browser. Open a chapter in its original page to view images and course materials.

## Run locally

Use Python 3.13+, Node.js 22.12+ and npm. From the repository root, activate your Python virtual environment and run the following commands.

```bash
python -m pip install -r requirements.txt -r requirements-webui.txt
python -m playwright install firefox chromium
npm --prefix webui ci
npm --prefix webui run build
python webui_server.py
```

Open [the local workspace](http://127.0.0.1:8765). The server listens on the loopback interface. Browser sessions stay in server memory. The **本机登录状态** option reads the CLI’s local `cookies.txt` when you select **连接并读取课程**.

After connecting, use **学习通官网** or **打开学习通** to open the portal with your current account. Use the chapter menu to open its official page, quiz, document, reading or live tab. In chapter practice, **在学习通作答** opens the official quiz. These actions open tabs in a dedicated Chromium window on the local desktop. Disconnecting from the WebUI closes that window.

Open **学习任务**, select your courses and choose a mode in **学习设置**.

| Mode | How it runs |
| --- | --- |
| **静默后台** (default) | The script starts muted, headless Firefox for the course player and quizzes. Manual items go to **待处理事项** and the queue moves on. |
| **纯脚本** | Python processes supported editable chapter quizzes over HTTP. Media and steps that require the official page go to **待处理事项**. This mode runs without Playwright or a browser process. |
| **桌面播放器** | A visible Chromium window opens the course player. The queue waits when you need to read, answer or verify your identity. |

For a script-only installation, install `requirements.txt` and skip the Playwright install commands. Firefox is required for **静默后台**. Chromium is required for **桌面播放器** and for opening official links with the connected WebUI account. In **待处理事项**, click a chapter title to use your current browser or **用 WebUI 账号打开** to use your connected account in Chromium.

Background results appear in the WebUI. Enable **后台任务结束或出错时也发送通知** in the notification settings to use your configured provider. You can close the WebUI tab while the local service runs. Quizzes can save drafts or submit according to your answer coverage threshold. Pause, resume, skip or stop a queue from the task panel.

The player opens chapters through the official course catalogue. Background queues prioritize unlocked chapters with outstanding task points. During playback, the task panel shows elapsed time, duration and the speed reported by the player. A finished video counts towards the playback total even if its chapter still has a manual quiz.

Each course row in **学习任务** shows its question banks and submission threshold. Open **题库设置** to change provider order, credentials or submission for that course. **恢复账号默认设置** restores inheritance from the account settings. **GitHub 安全微伴题库** downloads a SHA-256-verified JSON file to `saves/question-banks/` and matches single- and multiple-choice questions locally by title, type and option text. The dataset covers WeBan material. Chaoxing course coverage varies. [Pinned WeBan data](https://github.com/hangone/WeBan/blob/e907e6150f374fddde44baed558c23c746f70891/answer/answer.json) · [GPL-3.0 license](https://github.com/hangone/WeBan/blob/e907e6150f374fddde44baed558c23c746f70891/LICENSE)

In **学习设置 → 课程**, **同时学习的章节数** sets the number of concurrent chapters in background modes from 1 to 8. The default is 1. Concurrent players share a Firefox session. Each active chapter shows its elapsed media time or quiz lookup count. Pause, resume and stop apply to the queue. In the default queue, each chapter has a skip button and manual steps appear under **待处理事项**.

Enable **学习通确认完成后再进入本课下一章** alongside automatic submission in the course's **题库设置** to run that course in order. Other selected courses can still run concurrently. A directory entry marked complete can still have an unsubmitted quiz. Quiet mode opens that quiz without replaying the chapter media. Editable blank quizzes use the configured providers. Existing drafts and protected quizzes go to the account owner for completion on the official page. A submission receipt lets the queue advance after the chapter's other work finishes. An interruption holds the current chapter and the queue rechecks its official completion status every 30 seconds. Select **起始章节** to start a single-course queue at a specific chapter.

In account or course quiz settings, choose an OpenAI-compatible provider or SiliconFlow under **题库顺序**. Enter the API address and key, then click **获取模型列表**. The list uses the current form values. Search for a model or type its ID, then click **保存设置**. You can reuse a saved key for the same connection. Opening settings also checks the cached question bank and saved provider fields.

Local practice supports bulk input and question-bank suggestions for ordinary questions. For protected quizzes, **复习测验** renders the course-provided font locally. Practice responses stay in the browser. Select **在学习通作答** to complete the official quiz. A queue waiting for confirmation offers the same practice and official-page actions. Account-specific settings and service credentials are stored under `saves/webui-settings/`, with owner-only file permissions on POSIX. External providers receive ordinary questions and options when queried. Protected quiz text is excluded from suggestions.

Open **运行记录** for chapter outcomes from browser tasks and local CLI runs. The page refreshes every four seconds and shows the latest 30 runs with up to 100 recent chapter results per run. Progress snapshots live under `saves/webui-runs/`.

### CLI controls in the workspace

Open **学习任务 → CLI 功能对照** for the in-app reference.

| CLI control | WebUI action |
| --- | --- |
| `--username`, `--password`, `--use-cookies` | Select phone login or the local CLI session at the sign-in screen. |
| `--config`, `--list` | Open **学习设置** to import the local `config.ini` or select another INI. An imported `course_list` updates the selection. Alternatively enter comma-separated course IDs, `all` or `*` under **按 CLI 课程 ID 选择**. Review the selection and click **开始学习**. |
| `--speed`, `--jobs` | Set playback speed and concurrent chapters in **学习设置 → 课程**. The directory-read worker count is separate. |
| `--notopen-action`, `--retry-interval` | Choose how to handle locked chapters and set the retry interval. |
| `--verbose`, `--debug` | Enable **记录详细任务日志** to display timestamped steps for the active queue. |
| `--auto-sign` | **现场事项** lists active check-ins for the selected course and opens the official activities page for personal check-in. Importing this flag enables the pre-run check. |
| `--add-learning-count`, `--target-count` | Open a chapter from the course directory to revisit it. The WebUI has no automatic target-count mode. |

This fork builds on [Samueli924/chaoxing](https://github.com/Samueli924/chaoxing). The upstream CLI documentation follows.

# :computer: 超星学习通自动化完成任务点(命令行版)

<p align="center">
    <a href="https://github.com/Samueli924/chaoxing" target="_blank" style="margin-right: 20px; font-style: normal; text-decoration: none;">
        <img src="https://img.shields.io/github/stars/Samueli924/chaoxing" alt="Github Stars" />
    </a>
    <a href="https://github.com/Samueli924/chaoxing" target="_blank" style="margin-right: 20px; font-style: normal; text-decoration: none;">
        <img src="https://img.shields.io/github/forks/Samueli924/chaoxing" alt="Github Forks" />
    </a>
    <a href="https://github.com/Samueli924/chaoxing" target="_blank" style="margin-right: 20px; font-style: normal; text-decoration: none;">
        <img src="https://img.shields.io/github/languages/code-size/Samueli924/chaoxing" alt="Code-size" />
    </a>
    <a href="https://github.com/Samueli924/chaoxing" target="_blank" style="margin-right: 20px; font-style: normal; text-decoration: none;">
        <img src="https://img.shields.io/github/v/release/Samueli924/chaoxing?display_name=tag&sort=semver" alt="version" />
    </a>
</p>
:muscle: 本项目的最终目的是通过开源消灭所谓的付费刷课平台，希望有能力的朋友都可以为这个项目提交代码，支持本项目的良性发展

:star: 觉得有帮助的朋友可以给个Star

## :point_up: 更新通知
20241021更新通知： 感谢[sz134055](https://github.com/sz134055)提交代码[PR #360](https://github.com/Samueli924/chaoxing/pull/360)，**添加了对题库答题的支持**  

## :books: 使用方法

### 源码运行（Python 3.13+）

1. clone 项目至本地

```bash
git clone --depth=1 https://github.com/Samueli924/chaoxing 
cd chaoxing
```

2. 安装依赖

```bash
pip install -r requirements.txt
```
或使用 `pip install .`（通过 pyproject.toml 安装依赖）

3. (可选直接运行)

```bash
python main.py
```

4. (可选配置文件运行)

> 复制config_template.ini文件为config.ini文件，修改文件内的账号密码内容

```bash
python main.py -c config.ini
```

5. (可选命令行运行)

```bash
python main.py -u 手机号 -p 密码 -l 课程ID1,课程ID2,课程ID3...(可选) -a [retry|ask|continue](可选)
```

> Tips:  
> 如果已安装低版本 Python 推荐使用 `uv` 运行：

```bash
uv run --python 3.13 main.py
```

使用配置文件运行 ：
```bash
uv run --python 3.13 main.py -c config.ini
```

### 打包文件运行
1. 从最新[Releases](https://github.com/Samueli924/chaoxing/releases)中下载exe文件
2. (可选直接运行) 双击运行即可
3. (可选配置文件运行) 下载config_template.ini文件保存为config.ini文件，修改文件内的账号密码内容, 执行 `./chaoxing.exe -c config.ini`
4. (可选命令行运行)`./chaoxing.exe -u "手机号" -p "密码" -l 课程ID1,课程ID2,课程ID3...(可选) -a [retry|ask|continue](可选)`

### Docker运行
1. 构建Docker镜像
   ```bash
   docker build -t chaoxing .
   ```

2. 运行Docker容器
   ```bash
   # 直接运行（将使用默认配置模板）
   docker run -it chaoxing
   
   # 使用自定义配置文件运行
   docker run -it -v /本地路径/config.ini:/config/config.ini chaoxing
   ```

3. 配置说明
   - Docker版本默认使用挂载到 `/config/config.ini` 的配置文件
   - 首次运行时，会自动将 `config_template.ini` 复制到该位置作为模板
   - 可以将本地编辑好的配置文件挂载到容器中，按照上述示例命令操作

### 题库配置说明

在你的配置文件中找到`[tiku]`，按照注释填写想要使用的题库名（即`provider`，大小写要一致），并填写必要信息，如token，然后在启动时添加`-c [你的配置文件路径]`即可。

题库会默认使用根目录下的`config.ini`文件中的配置，所以你可以复制配置模板（参照前面的说明）命名为`config.ini`，并只配置题库项`[tiku]`，这样即使你不填写账号之类的信息，不使用`-c`参数指定配置文件，题库也会根据这个配置文件自动配置并启用。

对于那些有章节检测且任务点需要解锁的课程，必须配置题库。

**提交模式与答题**
不配置题库（既不提供配置文件，也没有放置默认配置文件`config.ini`或填写要使用的题库）视为不使用题库，对于章节检测等需要答题的任务会自动跳过。
题库覆盖率：搜到的题目占总题目的比例
提交模式`submit`值为

- `true`：会答完题，达到题库题目覆盖率提交，没达到只保存，**正确率不做保证**。
- `false`：会答题，但是不会提交，仅保存搜到答案的，随后你可以自行前往学习通查看、修改、提交。**任何填写不正确的`submit`值会被视为`false`**

> 题库名即`answer.py`模块中根据`Tiku`类实现的具体题库类，例如`TikuYanxi`（言溪题库），在填写时，请务必保持大小写一致。

### 已关闭任务点处理配置说明

在配置文件的 `[common]` 部分，可以通过 `notopen_action` 选项配置遇到已关闭任务点时的处理方式:

- `retry` (默认): 遇到关闭的任务点时尝试重新完成上一个任务点，如果连续重试 3 次仍然失败 (或未配置题库及自动提交) 则停止
- `ask`: 遇到关闭的任务点时询问用户是否继续。选择继续后会自动跳过连续的关闭任务点，直到遇到开放的任务点
- `continue`: 自动跳过所有关闭的任务点，继续检查和完成后续任务点

也可以通过命令行参数 `-a` 或 `--notopen-action` 指定处理方式，例如：

```bash
python main.py -a ask  # 使用询问模式
```

### 章节学习次数配置说明

在配置文件的 `[common]` 部分，可以通过下面两个选项控制章节学习次数功能：

- `add_learning_count = false`：是否在完成刷课任务后，继续对课程章节执行学习次数增加
- `target_count = 100`：章节学习次数的目标总次数，程序会轮询课程章节直到达到该次数

当前实现会先完成所选课程的任务点，再统一执行章节学习次数增加流程。如果开启了 `add_learning_count`，它会作为刷课完成后的追加步骤执行，而不是独立模式。

### 自动签到配置说明

`--auto-sign` 命令行参数，或在 `[common]` 中设置 `auto_sign = true`，会在刷课开始前遍历本次要学习的课程，完成其中**当前正在进行**的签到活动。

- 只处理活动列表中 `status` 为进行中的签到，已结束或未开始的签到不会误触发
- 程序只运行一次检查，不会在刷课过程中轮询；签到开始时间晚于程序启动的，需要重启程序
- 手势签到、位置签到无法代替完成，服务端返回的提示（如距离限制）会原样记录到日志

**外部通知配置说明**

这功能会在所有课程学习任务结束后，或是程序出现错误时，使用外部通知服务推送消息告知你（~~有用但不多~~）

与题库配置类似，不填写视为不使用，按照注释填写想要使用的外部通知服务（也是`provider`，大小写要一致），并填写必要的`url`

## :heart: CONTRIBUTORS

![Alt](https://repobeats.axiom.co/api/embed/d3931e84b4b2f17cbe60cafedb38114bdf9931cb.svg "Repobeats analytics image")  

<a style="margin-top: 15px" href="https://github.com/Samueli924/chaoxing/graphs/contributors">
  <img src="https://contrib.rocks/image?repo=Samueli924/chaoxing" />
</a>

## :warning: 免责声明
- 本代码遵循 [GPL-3.0 License](https://github.com/Samueli924/chaoxing/blob/main/LICENSE) 协议，允许**开源/免费使用和引用/修改/衍生代码的开源/免费使用**，不允许**修改和衍生的代码作为闭源的商业软件发布和销售**，禁止**使用本代码盈利**，以此代码为基础的程序**必须**同样遵守 [GPL-3.0 License](https://github.com/Samueli924/chaoxing/blob/main/LICENSE) 协议
- 本代码仅用于**学习讨论**，禁止**用于盈利**
- 他人或组织使用本代码进行的任何**违法行为**与本人无关
