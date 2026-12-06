# 一张恢复盘能带走几块展板的承诺？

> 演练逻辑时钟：2026-12-06T20:30:00+08:00　当班：S7-晚班（P7）　小盘容量：**16384 字节（16 KiB）**

## 结论（先给答案）

恢复台共登记 **6 块展板终端**的当班承诺（按已签开机顺序编号 1–6）。
在本次选定的 **方案 A：一套压低体积的共享出版表底稿（BASE/v2，zlib）+ 直值端独立成包** 下，
16 KiB 小盘按签序装盘后，**实际带走 5 块展板的完整承诺**（T-A1, T-B1, T-A2, T-C1, T-B2）；
优先级最低的 T-D1 因容量余量不足被截断，登记为 `not_carried`，不伪装成恢复成功。

两轮故障重演的真实复机结果：

| 轮次 | 处置 | 正常启动 | 未能起 | 未装盘 | 能起的终端 |
| --- | --- | --- | --- | --- | --- |
| R0 | 原盘全材基线 | 5 | 0 | 1 | T-A1, T-B1, T-A2, T-C1, T-B2 |
| R1 | 撤去真正可用的出版表 `pub-table-day` | 3 | 2 | 1 | T-A1, T-A2, T-C1 |
| R2 | 材料原样；T-A1 换旧读头 RH-1 | 2 | 3 | 1 | T-A2, T-C1 |

**两回均保留至少一台能正常启动的终端**（R1 能起：T-A1, T-A2, T-C1；R2 能起：T-A2, T-C1）。

## 一、为什么选方案 A（对照测算，而非口头取舍）

题目给出两种装盘法。本演练采用 **A：共享压缩底稿 + 端侧按签授权切片装回**，理由与实测代价：

- 总馆当天确有两张**已出版表**，4 个终端本就是同表不同切片——共享底稿避免把同一批公开单元格重复装盘；
- 小盘 + 读头混用下，体积是硬约束；BASE/v2 用 zlib 压缩（实测 pub-table-week: 310B→216B；pub-table-day: 294B→208B）；
- 两个“必须出示自己当班获准图值”的终端（T-C1 旧读头 PKG/v1、T-D1 新读头 PKG/v2）各自带**可直接安装的成包**，
  因此即使共享底稿出事，盘上仍有与表无关的独立可启动端；
- A 的已知风险（共享材料坏了牵连多端、旧读头无重组能力）不回避：由复机登记逐端标清原因，并在 R1/R2 中真实重演。

同一 16 KiB 容量下，把所有端都改成**方案 B：按端各留一份能直接装的成包**（真实构建、真实计字节）：

| 方案 | 内容文件字节 | 清单预留 | 投影占用 | 按签序可带走承诺数 | 被截断端 |
| --- | --- | --- | --- | --- | --- |
| A 共享底稿 | 14022 | 2048 | 16070 | **5** | T-D1 |
| B 按端成包 | 13612 | 2048 | 15660 | **1** | T-B1 |

> 结论：这张小盘上，方案 A 按签序兑现 **5** 块展板的承诺（T-A1, T-B1, T-A2, T-C1, T-B2）；方案 B 的隔离代价是容量更快用完，同盘只能按签序带走 **1** 块（T-A1，截断 T-B1）。隔离性在本演练里由“逐端封签 + 逐端登记”补足，而不是靠重复装整包。

## 二、发布侧可导出材料与复核依据

导出目录 `recovery_materials/` 为真实文件树，盘内 `DISK_MANIFEST.json` 由恢复台封签，每个工件另有 HMAC-SHA256 封签侧车，清单记录 sha256/字节/类型/包版。复核链：

1. `PROVENANCE.json(.sig)`：全部**已确认发布**（release_id、query_key、期次、公开单元格/公开值、指纹、ledger ack 确认与计费）；
2. 切片归属：`slice_attributions` 把每张表的 `(period, slot)` 切片指到具体终端与期望公开值；
3. 有效期：每条承诺带 `valid_from/valid_until` 与 P7 当班 S7-晚班窗口，运行时钟 2026-12-06T20:30:00+08:00 在窗口内；
4. 运行器重算切片单元格求和、比对承诺图值、验封签与哈希，并用既有 `privacydesk.board.DisplayBoard` 配合 `PublicationIndex` 做真实周期挂展校验。

装盘文件清单（方案 A，`recovery_disk/`）：

- `PROVENANCE.json`
- `PROVENANCE.json.sig`
- `bases/c5646380cb041ff1.base.zlb`
- `bases/c5646380cb041ff1.base.zlb.sig`
- `bases/d43691f3aa1f16f1.base.zlb`
- `bases/d43691f3aa1f16f1.base.zlb.sig`
- `packages/T-C1.panel.frame`
- `packages/T-C1.pkg.json`
- `packages/T-C1.pkg.json.sig`
- `registry/terminal_registry.json`
- `registry/terminal_registry.json.sig`

## 三、恢复台登记：各端包版、开机顺序与当班承诺

登记文件 `recovery_desk/terminal_registry.json`（恢复台密钥封签），复机登记逐轮写入 `verification/registry_r0.json`、`registry_r1.json`、`registry_r2.json`。

| 签序 | 终端 | 分馆/展板 | 路由 | 登记读头→可读包版 | 当班承诺图值 | R0 | R1 | R2 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | T-A1 | 甲馆主展板（周表双切片） | 表切片 | RH-2（可读 PKG/v1/PKG/v2/BASE/v2） | 3 | ✅ 启动成功 | ✅ 启动成功 | ❌ 未能起（读头版本读不了该包版） |
| 2 | T-B1 | 乙馆主展板（日表早） | 表切片 | RH-2（可读 PKG/v1/PKG/v2/BASE/v2） | 2 | ✅ 启动成功 | ❌ 未能起 | ❌ 未能起 |
| 3 | T-A2 | 甲馆侧展板（周表午） | 表切片 | RH-2（可读 PKG/v1/PKG/v2/BASE/v2） | 3 | ✅ 启动成功 | ✅ 启动成功 | ✅ 启动成功 |
| 4 | T-C1 | 丙馆当班值图屏（直值） | 当班直值 | RH-1（可读 PKG/v1） | 1 | ✅ 启动成功 | ✅ 启动成功 | ✅ 启动成功 |
| 5 | T-B2 | 乙馆侧展板（日表晚） | 表切片 | RH-2（可读 PKG/v1/PKG/v2/BASE/v2） | 1 | ✅ 启动成功 | ❌ 未能起 | ❌ 未能起 |
| 6 | T-D1 | 丁馆公共展板（直值） | 当班直值 | RH-2（可读 PKG/v1/PKG/v2/BASE/v2） | — | ⏳ 未装盘 | ⏳ 未装盘 | ⏳ 未装盘 |

R2 中 T-A1 的实际读头已被换成 **RH-1 旧读头**（登记读头仍为 RH-2，复机登记同时记录 `registered_head` 与 `actual_head`）；其所需 `BASE/v2` 不在 RH-1 可读版本内，在格式闸门即被拦下，不读字节、不装图。T-C1 本就是 RH-1 + `PKG/v1` 直包，故换头事件不影响它。

## 四、两轮变动对照：实际变动的装盘件与终端

### R0 → R1：撤去一份真正可用的出版表

- 撤前可用性核验：{"release_id": "d43691f3aa1f16f1", "cell_count": 2, "whole_table_public_sum": 3, "assigned_slice_values": {"T-B1": 2, "T-B2": 1}, "sealed_and_confirmed": true}
- 物理删除（演练副本 `verification/rehearsal_disk/`）：`bases/d43691f3aa1f16f1.base.zlb, bases/d43691f3aa1f16f1.base.zlb.sig`
- 磁盘树哈希确实变化：`True`；
- 终端变动：
  - **T-B1、T-B2**（同用 `pub-table-day` 切片）：R0 `booted` → R1 `failed / 清单在列但文件被撤/丢失`，清单在列但底稿文件被撤，未产生安装帧；这正是共享底稿“一份坏料牵连多端”的实测；
  - T-A1、T-A2（另一张周表 `pub-table-week` 底稿仍在）与 T-C1（独立 PKG/v1 直包）照常启动；
  - T-D1 仍为 `not_carried`（容量截断，与本次撤表无关）。

### R1 → R2：材料原样，高优先端换旧读头

- R1 与 R2 两轮之间演练盘全部文件 sha256 一致：`True`（没有补文件、没有重切包）；
- 终端变动（仅此一端）：
  - **T-A1**（签序第 1，最高优先）：R1 为 `booted`，实际读取装盘件 `bases/c5646380cb041ff1.base.zlb, bases/c5646380cb041ff1.base.zlb.sig` 并装回切片帧；R2 换 RH-1 后 `failed / 读头版本读不了该包版`，R2 实际加载装盘件为 **无**——格式闸门在读取任何工件字节之前拦下，`loaded_artifacts=[]`；
  - T-B1/T-B2 维持 R1 的缺表失败；T-A2（RH-2 读周表底稿）、T-C1（RH-1 读 PKG/v1）继续启动；
  - 同一 `BASE/v2` 周表底稿仍在盘上且仍被 T-A2 成功读取——共享料的存活由逐端登记分别证明。

### 逐端三轮状态与装盘件对照

| 终端 | R0 状态/原因 | R1 状态/原因 | R2 状态/原因 | R2 实际读到的盘件 |
| --- | --- | --- | --- | --- |
| T-A1 | ✅ 启动成功 | ✅ 启动成功 | ❌ 未能起<br>读头版本读不了该包版 | — |
| T-B1 | ✅ 启动成功 | ❌ 未能起<br>清单在列但文件被撤/丢失 | ❌ 未能起<br>清单在列但文件被撤/丢失 | — |
| T-A2 | ✅ 启动成功 | ✅ 启动成功 | ✅ 启动成功 | bases/c5646380cb041ff1.base.zlb, bases/c5646380cb041ff1.base.zlb.sig |
| T-C1 | ✅ 启动成功 | ✅ 启动成功 | ✅ 启动成功 | packages/T-C1.pkg.json, packages/T-C1.pkg.json.sig, packages/T-C1.panel.frame |
| T-B2 | ✅ 启动成功 | ❌ 未能起<br>清单在列但文件被撤/丢失 | ❌ 未能起<br>清单在列但文件被撤/丢失 | — |
| T-D1 | ⏳ 未装盘<br>容量截断：材料未装盘 | ⏳ 未装盘<br>容量截断：材料未装盘 | ⏳ 未装盘<br>容量截断：材料未装盘 | — |

每端的九步闸门明细、屏幕文本、安装文件哈希见 `verification/registry_r0.json` / `registry_r1.json` / `registry_r2.json`；实装帧在 `verification/installed_r{0,1,2}/<终端>/panel.frame`，可直接打开核对非空且含真实公开值。

## 五、两条随仓短例与 Git 原树比对

- **已付款件重复取件 (paid-item repeat pickup)**：通过=True；同一已付款发布重复取件返回同一 release/图值，计费仍为 1.0（原树 `baseline_checks/replay.py` 在 Git worktree `.verify/original-tree @ c9df63f` 中重跑 OK，日志 `verification/logs/original_replay.log`）。
- **板面更期后处置迟件 (late item after period rollover)**：通过=True；P6 真发布在 P7 展板被 `PeriodMismatch` 拒绝（exhibit '1b31ceadcd0f6f1f' is for period 6, board shows period 7），P7 现任件可挂（原树 `baseline_checks/stamp.py` 重跑 OK，日志 `verification/logs/original_stamp.log`）。
- Git 临时挂出原树比对脚本：`scripts/verify_original_tree.sh`；汇总 `verification/logs/git_compare.txt`：原树 OK (1 tests) / OK (1 tests) / 套件 OK (24 tests)；主树 OK (1 tests) / OK (1 tests) / 套件 OK (44 tests)；被跟踪 Python 源码改动数=0（README 文档更新 1 处；新增恢复层全部为未跟踪文件，原 `privacydesk`/`tests`/`baseline_checks` 的 .py 源码逐字节未改）。
- 恢复层重复取件幂等：R0 与 R0b（同盘第二次取件）各端安装帧 sha256 完全一致 = True（`verification/registry_r0b_repickup.json`）。

## 六、诚实性边界

- 所有“启动成功”的终端都从**真实写入终端根的帧文件回读**，且屏幕值等于总馆已确认发布的公开值/切片求和与当班承诺；没有空图，也没有恢复侧自行生成的数；
- 读不到/被撤/读头不兼容/期次更期的端一律 `failed` 或 `not_carried` 并带原因码，登记册可从“机器接到的包”核出哪些端没能起；
- 本演练的扰动机制（HMAC、zlib、帧格式）是确定性教学实现，与仓内 `privacydesk` 的 mock 机制同级；字节数与文件是真实的，可复跑 `python3 recovery_drill.py` 重新生成全部产物。

## 复跑

```bash
python3 recovery_drill.py            # 重建材料/小盘并跑三轮演练 + 生成报告
python3 -m unittest discover -s tests -v   # 全部测试（含恢复层）
bash scripts/verify_original_tree.sh  # Git worktree 挂原树重走两条随仓短例
```
