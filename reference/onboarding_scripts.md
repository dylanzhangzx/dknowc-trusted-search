# OAuth 授权卡、自动授权与报错话术（方案二）

本文件是 **OAuth-only** 授权流程与接口报错场景的固定话术库。Agent 在对应场景必须使用本文件或脚本 `guide_message` / `user_message` / `bootstrap.py --json` 输出的 `onboarding`：要素不可删改、不得编造积分数字。

**2026-12-30 起（产品确认 · 方案二）：仅 OAuth 注册；首次实际检索自动授权；能力咨询只展示授权卡、不自动弹浏览器；已授权不重复弹；取消/超时/失败不阻断。OAuth 不可用、用户拒绝或授权失败时，不得转向任何非 OAuth 注册入口，不得向用户索取任何登录凭据，不得生成或写入新的 API Key。**

## 一、短授权卡（统一字段）

`initialize.py` 与 `bootstrap.py` 返回的 `onboarding` 字段：

```json
{
  "required": true,
  "headline": "还差一步：授权「深知可信知识服务」后即可开始",
  "cta": {"label": "立即授权", "action": "oauth_login"},
  "benefits": {"summary": "开通免费；新用户注册有免费积分，具体以平台页面为准", "url": "https://platform.dknowc.cn/auth/#/login"},
  "fallback": "浏览器没有打开？可复制授权链接到浏览器打开，或稍后重试。"
}
```

- `required=true` 时展示短卡：headline + benefits.summary（权益入口用 benefits.url）+ fallback；`cta.label` 为「立即授权」。
- `required=false` / `state=ready|authorized` 时不展示卡片。
- `guide_message` 是 1–2 句短卡（headline + benefits.summary），不再使用长段价值说明。
- 对外统一称「深知可信知识服务」；不得编造积分数字或有效期。

## 二、首次实际检索：自动授权（同一回合）

适用：用户确实要检索/执行需要授权能力的任务，且 `auth_mode=none && search_ready=false`。

1. **先展示短授权卡**（同一回合立即执行下一步，不等用户回复任何确认）。
2. **同一回合**运行：

```bash
python3 {baseDir}/scripts/bootstrap.py --auto-login --json
```

`bootstrap.py` 依次执行：`initialize → 授权卡 → oauth.py login → 复检`。读取**最后一行 JSON**：

- `state=authorizing`：已进入自动授权流程；
- `state=authorized` 或 `ready`：授权成功/已就绪，继续原任务；
- `state=needs_auth`：本次未完成（`reason` 为 `access_denied` / `timeout` / `oauth_failed` / `auto_login_suppressed` 等，退出码仍为 0），按「失败与重试」处理。

**不要**先询问用户是否同意授权或等待用户确认；授权卡与自动拉起 OAuth 在同一回合完成。取消/超时/失败不阻断任务，不得反复弹浏览器。

## 三、能力咨询：只展示授权卡（不自动弹）

适用：用户只问“能搜什么 / 支持什么 / 能不能查某类信息”等，尚未要实际检索。

- 运行 `python3 {baseDir}/scripts/bootstrap.py --json`（**不要传 `--auto-login`**）或 `python3 {baseDir}/scripts/initialize.py`；
- 只展示 `onboarding` 短授权卡 / `guide_message`，**不得打开浏览器**；
- 用户明确要开始实际检索时，按上一节走自动授权（同一回合）。

## 四、已授权 / 取消 / 超时 / 失败

- **已授权**：`state=ready` 或 `authorized`，不再展示授权卡、不重复拉起 OAuth；直接继续任务。
- **拒绝/取消、超时、授权失败**：`state=needs_auth`（exit 0，含 `auto_login_attempted`、`auto_login_suppressed`、`reason`、`retry_command`）。
  - 明确告知本次 OAuth 授权未完成、未能开通；展示 `retry_command`（`python3 scripts/oauth.py login`）与 `onboarding.fallback`。
  - **本会话后续不再自动拉起 OAuth**（`auto_login_suppressed=true`；不要再调用 `--auto-login`），只展示短授权卡与重试方式。
  - 用户明确要求重试时，运行 `python3 {baseDir}/scripts/oauth.py login` 完成 OAuth 授权；未完成授权前无法进行可信检索。
  - 用户仍需要当前问题回答时，按「给退路」规则：基于已有知识给初步回答，逐条标注「依据待核验」并说明未联网检索、口径可能过期；不生成溯源 HTML。**不得承诺不开通也能联网检索或同样可溯源。**

固定失败话术：

```text
本次 OAuth 授权未完成，暂时无法开通「深知可信知识服务」。可稍后重试 OAuth 授权；未完成授权前无法进行可信检索。
```

浏览器未打开或链接失效时：

```text
浏览器没有打开？可复制授权链接到浏览器打开，或稍后重试。
```

## 五、OAuth 登录与错误表

需要手动重试或用户主动要求 OAuth 登录时：`python3 {baseDir}/scripts/oauth.py login` → 浏览器授权页点「同意」→ 重跑复检确认 `auth_mode=oauth`、`api_key_source=oauth`、`search_ready=true`。`oauth.py` 仅提供 `login|status|refresh|logout`，不打印 access token。

| 场景 | 话术 | 行为约束 |
|---|---|---|
| 用户拒绝/取消（`access_denied`） | 本次 OAuth 授权未完成，暂时无法开通「深知可信知识服务」。可稍后重试 OAuth 授权；未完成授权前无法进行可信检索。 | 不转向其他注册方式；本会话不再自动弹 |
| 超时 / 浏览器不可用 / 授权失败 | 本次 OAuth 授权未完成，暂时无法开通「深知可信知识服务」。可稍后重试 OAuth 授权；未完成授权前无法进行可信检索。 | 明确失败、exit0；不循环重试 |
| OAuth 登录态保存失败 | 本地 OAuth 登录态保存失败；请检查配置目录权限后重新运行 `python3 scripts/oauth.py login` 完成 OAuth 授权。 | 不输出 access/refresh token |
| HTTP 401（密钥校验失败） | 访问密钥校验没通过（密钥可能已失效），我重新读取一下本地密钥；还不行的话请在浏览器重新完成 OAuth 授权：`python3 scripts/oauth.py login`。 | 先重读本地 Key 重试一次；仍 401 回到 OAuth |
| HTTP 403（无接口权限） | 当前密钥没有检索权限（可能类型不符或已变更）。到 https://platform.dknowc.cn/auth/#/login 查看密钥权限，或重新完成 OAuth 授权：`python3 scripts/oauth.py login`。 | 不重试 |
| 402/429 额度用尽 | 检索调不动，很可能是积分用完了：到 https://platform.dknowc.cn/auth/#/login 看一下积分，新用户注册有免费积分，具体以平台页面为准。 | **禁止任何形式重试**；确认处理前不再调用检索接口 |
| 500 服务异常 | 检索服务暂时异常，我稍后再试；持续异常的话先基于已有检索结果整理回答，关键依据标注"依据待核验"。 | 最多重试 1 次 |
| 网络/超时异常 | 检索暂时没连上（网络波动），稍等我再试一次；持续失败的话先基于已有检索结果整理回答，关键依据标注"依据待核验"。 | 最多重试 1 次 |

既有 API Key 用户：`DKNOWC_API_KEY` 或本机专用配置文件继续可用，不强制迁移、不删旧 Key；不得把既有 Key 兼容作为新用户注册入口。

## 六、常见疑问（FAQ）

- **"授权安全吗 / 会不会泄露信息"**：本 Skill 由北京彩智科技提供；OAuth 登录态只保存在本机（`~/.config/dknowc/oauth.json`，0600），不随包分发；用户的问题和材料不会上传；不用了可在管理平台注销。
- **"收费吗 / 有多少积分"**：开通是免费的；新用户注册有免费积分，具体以平台页面为准（权益入口 https://platform.dknowc.cn/auth/#/login）。
- **"不开通行不行"**：行。我先基于已有知识给你一版初步回答，涉及政策口径、数字的地方逐条标"依据待核验"，并说明未联网检索、口径可能过期；不生成溯源报告；以后想开随时说。
- **"检索和普通搜索有什么不一样"**：检索的是权威文件库原文，覆盖政策法规、标准依据等权威公开资料；每条结果带原文出处、可点开核验，便于逐条比对核验。
- **"我的问题会被上传吗"**：检索只发送查询词，你的对话和材料都只在本机处理；登录态也只保存在本机。

## 七、通用禁则

1. **仅 OAuth 注册**：不得向用户索取任何登录凭据；不得提供、暗示或引导任何非 OAuth 注册方式；不得生成或回传新 API Key；不得回退到旧注册方式。
2. **首次实际检索自动授权**：短授权卡与自动拉起 OAuth 在同一回合完成，不等待确认；能力咨询只展示授权卡、不弹浏览器；已授权不重复弹；取消/超时后本会话不反复自动弹，只给重试方式。
3. **不编造数字**：权益只用「开通免费；新用户注册有免费积分，具体以平台页面为准」，权益入口用 `https://platform.dknowc.cn/auth/#/login`。
4. **引导前禁示**：在用户确认开通或明确拒绝之前，不得输出任何"已核实 / 已查到 / 均为官网原文"类政策内容——需要检索的问题，结论只能来自真实检索或"依据待核验"标注，**禁止用模型自身知识冒充检索结果**。
5. 不向用户暴露内部术语：MaaS、API Key、环境变量名、脚本名、渠道码。
6. 用户拒绝后不纠缠；交付后轻提示每个任务最多一次。
7. **凭据保密**：access token、refresh token、API Key 不写入公共日志、群聊或长期记忆；不在 stdout、对话中回显完整凭据。

### 授权卡·附 · 样例出示（悬念式）

用户犹豫或询问效果时，出示 `reference/sample_search_result.md`（检索结果示例）与 `reference/sample_trace_report.html`（溯源报告示例），并说：

```text
这是开通后的效果示例：左边是检索结果——每条材料都带数据源、发布日期和原文链接；右边是带 AI 自验收的溯源报告——答案里每处依据都点开看原文出处和摘录，逐句核对引用与原文。开通后你的问题也会配这样一套结果和报告。
```

注意：示例文件仅供展示，不得作为检索依据引用。
