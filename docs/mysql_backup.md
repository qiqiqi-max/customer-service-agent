# MySQL 备份与恢复

从仓库根目录运行这些命令。工具使用 Python 3.10+，将应用库的 InnoDB 表结构和数据保存在 SQL 文件中，其中包括 `alembic_version`。备份可以与正常数据读写并行进行。备份期间应暂停 Alembic 迁移、表结构修改和表重命名。源库中的视图、触发器、存储过程、函数、事件、非 InnoDB 表和跨库外键会使备份失败。

## 在 Compose 中备份

工具调用运行中的 `db` 服务里的 MySQL 客户端，使用该服务设置的应用数据库账号。备份文件写到运行 Python 的主机。

```bash
install -d -m 0700 output/mysql-backups
python -m backend.tools.mysql_backup --compose --env-file .env.production backup --database customer_service --output output/mysql-backups/customer_service-2026-12-06.sql
```

按部署实际的 `MYSQL_DATABASE` 选择库名。输出目录必须已存在，并支持同目录硬链接，例如本地 NTFS 或常见 Linux 文件系统。只有完整备份通过写入并同步到磁盘后，工具才以指定名称发布它。指定已存在的路径会失败，原文件保持完整。备份包含应用数据，请存放在受限目录，并通过受控渠道保存和传输。

## 在独立 Compose 项目中恢复

为恢复单独准备一个环境文件，例如将 `.env.production.example` 复制为 `.env.production.recovery`。填写独立的数据库密码，将 `MYSQL_DATABASE` 设为 `customer_service_restore`，同步修改 `DATABASE_URL` 中的库名和应用账号密码，并设置 `PRODUCTION_ENV_FILE=.env.production.recovery`。将文件保存在版本控制之外。

仅启动恢复项目的 `db` 服务。首次启动时，MySQL 会在新卷上创建空库并为指定的应用用户授权。使用与生产项目不同的项目名称和数据库卷，并在校验完成前保持恢复项目的应用和迁移服务停用。

```bash
docker compose --env-file .env.production.recovery --project-name csa-restore up -d --wait db
python -m backend.tools.mysql_backup --compose --env-file .env.production.recovery --project-name csa-restore restore --database customer_service_restore --input output/mysql-backups/customer_service-2026-12-06.sql
```

执行带有明确目标库和输入文件的 `restore` 命令即确认导入。目标必须已存在，没有表、视图、例程或事件，并由当前账号直接持有库级元数据权限。恢复工具在导入连接内检查库是否为空，并使用 MySQL 会话锁防止两个该工具的恢复任务同时操作同一目标。恢复期间让其他客户端保持断开，避免产生并发写入。

恢复只接受该工具生成的备份。SHA-256 校验用于发现意外改动和文件截断，因此应从可信的存储位置取用备份，使用仅在目标库上有权限的账号。MySQL 会逐个提交表结构变更，导入途中失败时，先检查库状态，再使用新的空库重试。恢复成功后，核对 `alembic_version`、关键表的行数和代表性记录，再把应用连到恢复库。

## 使用主机上的 MySQL 客户端

在 Windows 或 Linux 上，把与服务器兼容的 Oracle MySQL 8.x 客户端 `mysql`、`mysqldump` 放入 `PATH`，也可通过 `CSA_MYSQL_CLIENT` 和 `CSA_MYSQL_DUMP` 指定客户端的完整路径。设置 `CSA_MYSQL_HOST`、`CSA_MYSQL_USER`、`CSA_MYSQL_PASSWORD` 和可选的 `CSA_MYSQL_PORT`，默认端口为 3306。连接要求 TLS。连接远程服务器时，设置 `CSA_MYSQL_SSL_CA` 为可信 CA 文件路径，以验证服务器身份。可通过密钥管理器或无回显输入设置密码，避免在命令行参数和 shell 历史中写入密码。

Linux 示例从使用仅授予应用库所需权限的专用账号进行备份开始：

```bash
export CSA_MYSQL_HOST=127.0.0.1 CSA_MYSQL_PORT=13397 CSA_MYSQL_USER=customer_service_backup
read -rs -p 'Backup MySQL password: ' CSA_MYSQL_PASSWORD
export CSA_MYSQL_PASSWORD
python -m backend.tools.mysql_backup backup --database customer_service --output output/mysql-backups/customer_service-2026-12-06.sql
unset CSA_MYSQL_PASSWORD
```

PowerShell 示例使用事先配置好的独立 MySQL 恢复实例、空库和专用账号：

```powershell
$env:CSA_MYSQL_HOST = '127.0.0.1'
$env:CSA_MYSQL_PORT = '13398'
$env:CSA_MYSQL_USER = 'customer_service_restore'
$env:CSA_MYSQL_PASSWORD = [System.Net.NetworkCredential]::new('', (Read-Host 'Restore MySQL password' -AsSecureString)).Password
python -m backend.tools.mysql_backup restore --database customer_service_restore --input output/mysql-backups/customer_service-2026-12-06.sql
Remove-Item Env:CSA_MYSQL_PASSWORD
```

在已有的 MySQL 实例上，提前用管理员账号创建目标库，设置与源库兼容的字符集和排序规则，并授予恢复账号目标库范围内的建表和写入权限。备份和恢复账号都需要在各自的数据库上直接授予库级 `SELECT`、`TRIGGER`、`EXECUTE` 和 `EVENT`，以便检查所有表、触发器、例程和事件。仅有表级或角色继承的权限时，工具会拒绝执行。Compose 首次初始化为应用数据库账号授予的库级权限满足此检查。工具使用临时 MySQL 选项文件读取账号和密码，并隐藏客户端输出，避免错误信息带出连接配置或业务数据。
