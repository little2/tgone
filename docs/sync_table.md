# MySQL 单向同步

`sync_table.py` 管理以下 10 张表。所有表的结构跟随 master；`media_auto_send` 不同步表内数据：

```text
bot video photo animation document file_extension file_records
media_auto_send sora_content sora_media
```

首次 slave 数据表为空时复制所有数据；以后每轮按主键分页、比对整行，仅写入变化行。

| 表 | 默认增量条件（筛选 master） |
| --- | --- |
| `bot` | `check_timestamp >= slave 最小 check_timestamp` |
| `video`、`photo`、`animation`、`document` | `update_time >= slave 最小 update_time`，另包含 NULL 时间记录 |
| `file_extension` | `create_time >= slave 最小 create_time`，另包含 NULL 时间记录 |
| `file_records` | `updated_at >= slave 最小 updated_at`，另包含 NULL 时间记录 |
| `sora_content`、`sora_media` | `id > slave 最大 id` |
| `media_auto_send` | 自动建立/对齐表结构，不读写表数据 |

时间边界包含相等值，避免漏掉同一秒内的更新。每张表的起点在写入前读取一次，整轮固定。
slave 表为空或 datetime 字段全部为 NULL 时不加过滤；bot 的 NULL 时间戳按 0 计算。
datetime 的最小值忽略 NULL，但 master 的 NULL 时间记录始终纳入比对。
数据同步表仍通过全部主键检查，删除 master 已删除及 slave 独有的行。
slave 自行修改的数据仅在对应记录被筛选到时覆盖。
数据同步表被筛选到的记录，其主键、Bot Token、时间字段等所有普通字段均以 master 为准。
程序不启动 tgone，不导入远端配置，也不读取 tgone 的 `.env`。

## 配置与启动

使用已安装项目依赖的 Python（需要 `pymysql`、`python-dotenv`）：

```sh
cp .env.sync.example .env.sync
chmod 600 .env.sync
# 编辑 .env.sync，填写 master/slave 的连接信息。
python3 sync_table.py --check
python3 sync_table.py --once
# 如需补齐历史缺口、修复旧 ID 或时间范围外的数据：
python3 sync_table.py --once --full
```

前台持续执行，实时打印运行进度（默认每轮间隔 60 秒、每批 100 行、批次间暂停 0.1 秒）：

```sh
python3 -u sync_table.py
```

日志会显示当前轮次、连接情况、结构检查、每张表的删除检查及数据同步进度。
每批输出扫描/写入数量，每轮结束后显示耗时及下一轮等待时间。

后台持续执行并记录进度：

```sh
nohup python3 -u sync_table.py > sync_table.log 2>&1 < /dev/null &
echo $! > sync_table.pid
# 实时查看后台进度：
tail -f sync_table.log
```

停止：

```sh
kill "$(cat sync_table.pid)"
```

SIGTERM/SIGINT 会在当前数据库操作完成或超时后停止。未完成部分下次重新比对。
常驻部署建议由 systemd、Supervisor 或 launchd 管理该前台命令，提供重启与日志轮转。
单次检查和单轮执行失败时退出码为 1。持续模式的数据库连接或锁错误会记录错误码，等待后重试。
日志记录连接成功、master/slave、主机、端口、账号、数据库、操作阶段、表名、行数和错误码。
连接/登录失败会显示原始拒绝原因，并隐藏配置中的密码；SQL 数据操作错误只显示错误码对应说明，
避免唯一键冲突等原始报错泄露 Token 或媒体内容。单次检查/单轮执行失败显示“已停止执行”，
持续运行失败显示“本轮停止，下轮重新比对”。

默认配置文件为脚本旁的 `.env.sync`，也可用 `--env-file /path/to/file` 指定。
已导出的同名环境变量优先于配置文件。不要将真实 `.env.sync` 提交到版本库。
两端可分别配置 TLS：master 未配置 CA 时默认沿用原来的普通连接，slave 默认使用 TLS 并校验证书和主机名。
master 配置 CA 后默认启用 TLS。也可以显式指定模式：

```dotenv
SYNC_MASTER_SSL_MODE=DISABLED
SYNC_SLAVE_SSL_MODE=VERIFY_IDENTITY
```

`DISABLED` 不使用 TLS；`VERIFY_IDENTITY` 使用 TLS、验证证书及主机名，不回退到普通连接。
TLS 模式下未配置 SSL_CA 时使用 Python 的系统信任证书；服务器使用私有/自签 CA 时，
从数据库服务商取得 CA 文件后填写：

```dotenv
SYNC_MASTER_SSL_CA=/absolute/path/master-ca.pem
SYNC_SLAVE_SSL_CA=/absolute/path/slave-ca.pem
```

使用证书中匹配的服务器域名；自定义域名若不在证书有效主机名内，需改用服务商提供的域名。
错误 3159 表示服务器禁止明文连接；2026 或包含 CERTIFICATE_VERIFY_FAILED 的连接错误表示需要检查
CA、证书有效期或主机名。修改配置并重启后可先运行 `python3 sync_table.py --check` 验证。

## 数据库要求

- 两端数据库需预先存在，master/slave 必须是不同数据库。
- master 的 9 张数据同步表必须使用 InnoDB、有主键。
- 正常启动先检查 master/slave 的全部 10 张表，slave 缺表自动建立，已有表自动对齐 master 结构，
  全部校验通过后才同步数据。结构检查成功后缓存结果，后续轮次及断线重连仅同步数据。
  启动阶段连接/检查未成功时，下轮仍会重试，直到结构检查完整通过。
  结构复核失败会列出表名和差异字段/索引，在持续模式下等待后重试；`--once`/`--check` 则以退出码 1 结束。
- 对齐范围包括字段类型、默认值、可空性、字段顺序、生成表达式、字段注释、主键、普通/唯一索引、
  外键、CHECK 约束及 SHOW CREATE TABLE 中的引擎、字符集、排序规则等表选项。
  不比较 AUTO_INCREMENT 当前计数值。slave 多出的字段、索引和约束会移除，删除字段会丢弃该列数据。
  不删除清单外的表，也不修改 master。
- MySQL 与 MariaDB 的等价表达会先归一化比较：忽略整数显示宽度（保留 ZEROFILL 宽度）、
  兼容 CURRENT_TIMESTAMP/current_timestamp()、显式/隐式 DEFAULT NULL、元数据 DEFAULT_GENERATED 标记。
  字段比较以实际元数据为准，兼容继承/显式 COLLATE 以及数值默认值是否带引号的输出差异。
  类型长度、精度、UNSIGNED、引号内的默认值/枚举/注释等实际差异仍会检查。
- `media_auto_send` 同样对齐结构，保留本地任务行，不从 master 复制任务数据。
- `--check` 始终只检查，缺表或结构不同会列出表名并退出，不执行 DDL/DML。
  `--create-missing` 保留兼容旧命令，现在无需该参数即可自动建表。
- master 账号仅需这些表的 SELECT 权限；建议专用只读账号。
- slave 账号需要 SELECT、INSERT、UPDATE、DELETE 和读取表/索引元数据的权限。
  自动对齐结构还需要 CREATE、ALTER、INDEX，以及服务器要求的相应外键权限。
- slave 同步表不允许触发器，也不允许与清单外表存在外键关系。
  不支持表达式唯一索引和生成列唯一索引。
- 不同步用户权限、事件、存储过程或触发器；不支持自动对齐分区表、时态表和视图。
  两端需支持兼容的 SHOW CREATE TABLE/DDL 语法。运行期间避免并发改表；master 结构变更后需重启同步程序，
  才会重新检查并对齐 slave。

## 自动结构对齐与在线 DDL

使用 master 的 SHOW CREATE TABLE 生成结构变更；先检查清单外的外键依赖，再移除同步表的外键，
建立缺表或 ALTER 已有表，最后按 master 恢复外键并重新核对全部结构。
建表不会复制 master 的行数据；之后仍按各表增量规则复制。
日志显示表名、create_table/alter_table/drop_foreign_key/add_foreign_key 和变更数量，不打印 SQL 默认值。

已有表的变更指定 `ALGORITHM=INPLACE, LOCK=NONE`，不自动降级为阻塞式 COPY。
某些类型转换、增加自增字段、全文索引等操作可能不支持该模式；此时程序报错并停止当前轮次，
需要在维护窗口完成不支持的变更后再运行。在线 DDL 仍可能有短暂元数据锁并消耗 CPU/IO；
锁等待使用前述会话超时，不保证任意结构变化都能无阻塞完成。
参见 [MySQL 在线 DDL 文档](https://dev.mysql.com/doc/refman/8.0/en/innodb-online-ddl.html)。

DDL 会隐式提交，不能跨表整体回滚；断线或失败时可能已完成部分结构修改或移除了部分外键。
下次重新对比并继续，全部结构校验通过之前不开始数据同步。DDL 没有跨服务器原子快照。

## 负载与一致性

每批默认读取 100 行，批次间休息 0.1 秒；每轮完成后休息 60 秒。
主键游标分页，不使用 OFFSET、不执行 LOCK TABLES、不持有整表快照。
源端仅执行普通 SELECT/SHOW，连接同时设置事务只读。
slave 的覆盖写入按单行短事务提交，删除按小批次提交。
会产生正常的行锁；行锁及元数据锁等待默认限制为 2 秒，网络读写超时默认 15 秒。
遇到锁等待、断线等数据库错误，停止本轮，重新连接并在下一轮修复，避免持续占锁重试。
`--batch-size`、`--batch-pause`、`--interval`、`--lock-timeout`、`--timeout` 可调。

这是按字段筛选的增量读取，不是 binlog 复制；删除检查仍遍历全部主键。
时间表的变化需要反映在所选时间字段中，且不可早于 slave 的起点。
`file_extension.create_time` 通常只反映创建时间，早期记录的修改可能被跳过。
按最大 ID 同步只复制新增 ID，不覆盖已有 ID 的修改、不补最大 ID 以内的缺口。
上述历史差异、时间回退及时间范围外的 slave 修改，应执行 `--once --full` 修复。
`--full` 会对 9 张数据表取消时间/ID 筛选，`media_auto_send` 始终只同步表结构。
若 slave 最小值一直为 0 或早期时间，时间过滤仍可能读取大量数据。
时间过滤减少传输的数据量，不保证免于数据库扫描；程序不会自动添加字段索引。
适合可接受分钟级延迟、数据规模适中的镜像。单行超大媒体说明仍可能增加内存及网络压力，
可以减小批次。大表或高写入量应采用 MySQL 原生 binlog 复制。

不是跨库原子快照：master 在扫描期间持续写入时，slave 可能暂时混合不同时间的数据，后续轮次收敛。
程序不会锁住 master 业务来获得强一致快照。启动时先对齐表结构，后续复用结构，不支持同步期间并发改表。

slave 仅在同步专用连接设置 `FOREIGN_KEY_CHECKS=0`，防止清理独有行或修正唯一键冲突时触发级联删除，
误删本轮未变化的子记录。其他业务连接不受此会话设置影响；连接关闭后设置失效。
同步按子表删除、父表写入的顺序进行，但过程中或中断后，外键关系可能暂时不完整；
下一轮继续修复。重新启用外键检查本身不会验证已有数据。
slave 唯一键被错误主键占用时，删除冲突的 slave 行，再原样写入 master 行。

slave 的 9 张数据表应作为镜像使用，其业务写入会在增量范围内被覆盖；历史差异需用 `--full` 修复。
`media_auto_send` 数据完全保留为本地状态，不复制 master 任务，也不清理 slave 任务。
本程序不协调两端业务任务执行。

slave 上使用命名锁 `tgone_sync_table` 防止本脚本的多个实例同时执行。
没有维护进度表；重启时重新读取各表的时间/ID 起点，只写入当前筛选范围内的差异。
