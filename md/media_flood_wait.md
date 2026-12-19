# 媒体请求限流与恢复

所有 tgone 入口创建的 Telethon client 使用 `AccountTelegramClient`，登录确认账号 ID 后，
文字发送、媒体发送、实体解析、历史迭代查询和直接 `client(Request(...))` 都经过账号级 RPC 闸门。
main.py、NotificationService、HumanBotOperator、UserAccountManager 和媒体 worker
保留各自的 client 引用，但同一账号共用限速和 FloodWait 冷却，不再只有媒体 worker 受到限制。
登录过程中尚未取得账号 ID 的认证请求，以及 Telethon 的底层连接保活，不经过业务 RPC 闸门。

默认每次 RPC 完成后至少间隔 7 秒；缓存命中不占用发送间隔。
FloodWait 时保存服务器要求的等待时间，加 2 秒缓冲，之后仅重试触发限流的那次 RPC。
批量请求逐条发送，成功项不会因为其他项遇到 FloodWait 而重复发送。
异步锁与非阻塞文件锁不会阻塞 asyncio 事件循环；同账号的其他业务请求在冷却期间等待。
账号间使用独立状态。升级时会继承旧媒体队列数据库中尚未结束的冷却时间。

同一事件循环内的多个 client 按账号 ID 共用闸门。同机多个进程通过 `ACCOUNT_GATE_DIR`
内的账号文件锁、SQLite 发送时间和冷却时间协调；必须指向同一支持文件锁的本地持久化目录。
不同容器或服务器若没有共享这些文件，无法互相协调；这种部署应让同一账号只在一个实例执行请求。
新的限速文件与媒体任务队列分离，不代表媒体任务队列本身支持多个 worker 实例并行消费。
多个进程配置不同间隔时取已记录的较大值，避免较快的实例削弱账号限速。

SwitchBot 每轮冷却发送一条告警，包含请求类型、阶段、实际目标、消息用途、文件任务、恢复时间和排队数量。
账号级告警的排队数量不包含其他模块等待 RPC 的协程数量。
日志为 `[media-rate]`；恢复时间使用应用时区。`target` 是实际目标 ID 或尚未解析的用户名，
不是任务中的原始请求用户。`purpose` 用于区分 `bot_start`（唤醒）、
`bot_handshake`（握手）、`source_fetch_failed`（来源获取失败提示）、
`file_missing` / `doc_missing`（文件缺失提示）、`media_send_failed`（发送失败提示）。
其他调用以方法名作为用途；解析目标时用途带 `resolve:` 前缀。日志不输出消息正文或实体访问哈希。

## 配置

可在 CONFIGURATION JSON 或对应环境变量中设置：

| JSON 键 | 环境变量 | 默认 |
| --- | --- | --- |
| media_request_interval | MEDIA_REQUEST_INTERVAL | 7 秒 |
| media_backup_interval | MEDIA_BACKUP_INTERVAL | 45 秒 |
| media_queue_path | MEDIA_QUEUE_PATH | cache/media_queue_用户ID_BotID.sqlite3 |
| account_gate_dir | ACCOUNT_GATE_DIR | cache/account_gates（每账号一个 SQLite 文件和锁文件） |

文件编号请求和两个备份 bot 的任务存入 SQLite。备份每次发送后默认至少间隔 45 秒，
优先处理用户请求，按文件编号和备份目标去重；没有文件编号时按来源消息和目标去重。
成功备份记录保留，以免重启后重复备份。备份重新读取来源消息，来源删除后会失败。
相同用户、文件编号、回复消息的同时请求合并；不同用户仍分别接收文件。
同一来源 bot 的成功文件获取结果缓存 60 秒，成功唤醒 bot 后冷却 5 分钟。

文件从来源 bot 获取后，任务继续等待 file_records 更新，完成最终发送后才移除。
普通异常最多尝试 3 次，重试间隔为 120、240 秒；失败记录保留并发送告警。
再次提交相同请求可重新尝试失败任务。FloodWait 在 RPC 内等待，不消耗这 3 次重试。
队列最多保存 1000 个待处理任务，满时拒绝新增任务。

## 部署与排查

Render 等容器部署需要把 MEDIA_QUEUE_PATH 和 ACCOUNT_GATE_DIR 指向持久化磁盘。
修改后重启所有 tgone 实例；其他项目或尚未升级的实例不会自动接入此闸门。
调大间隔即时写入账号状态；需要调低已记录的较大间隔时，应停掉该账号所有实例，
同步配置后仅清理账号 settings 表的 interval 项，再重启，保留 cooldown_until 和 next_request。
仅保存在容器默认目录的文件，不能保证在重新部署后保留。
可以只读查询状态，不要在运行期间删除数据库或修改冷却时间：

```sql
SELECT kind, state, COUNT(*) FROM jobs GROUP BY kind, state;
SELECT job_key, attempts, error FROM jobs WHERE state = 'failed';
SELECT name, value FROM settings;
-- 在账号限速数据库中：cooldown_until / next_request 是 Unix 时间戳，interval 是秒数。
```

已有的历史日志无法自动转为待处理任务；上线后可在原 FloodWait 冷却结束后重新提交。
发生崩溃时采用至少一次处理：如果 Telegram 已发送成功而本地尚未记录完成，恢复后
可能重复发送。文件编号请求和备份之外的主目标、镜像任务仍使用现有内存流程，
但经过同一个限流入口。限流阈值由 Telegram 决定，固定间隔不能保证完全不再限流。
