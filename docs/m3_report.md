# M3 Linux 接续记录（未验收完成）

接续分支 m3-linux-acceptance-c9d7eb2，交接提交 69adbd983f5adf00698c4bcadd57ce6382178e63。
旧 `/workspace/Lace-budget-adaptation` 的 work 分支及未提交修改原样保留；本次使用
`/workspace/Lace-budget-adaptation-m3` 独立 checkout，不配置 WSL，不改写 M1/M2 底座。

## 实现

- 新增可信手写控制器 runner/SDK，复用 M1/M2 和短操作适配器。decision 先落盘，原 operation ID 分派，持久回执后提升记忆/RNG。局部模型/快照句柄贯穿训练、激活、预测和恢复。
- M2 资源拒绝独立持久化且不增加已接纳 fit 名额；同 ID 改 payload 拒绝。
- 短操作 decision/receipt 绑定加强，错误 STOP 回执不能推进检查点。
- 预测转录先预占、后持久化结果；重算决策复用同序转录，不免费重预测。
- 工程 MetricSpec 固定 reference=[2,2]、Q=null、r=5、整批 commit 顺序和百分比检查点；可信反馈不接受策略填写 HV。

## 验证与限制

基线 62 项测试在 Python 3.14.10 / torch 2.10.0+cpu Linux CPU 环境通过，10.803 秒。
开发阶段第一次子进程测试有两项因编辑源码期间重开旧身份而被拒绝；没有绕过身份检查。
正式留证在源码提交后、无并发编辑的完整回归中重验，结果以 registry/m3/gate1_linux.json 为准。

Gate 1 = pending：新增完整手写链路、真实退出/重开服务故障测试和训练进程组中断测试；
但这仍不是全部交接契约的通过声明。隔离 SDK transport、策略/预测累计 CPU 预占、
初始化全窗口及完整身份/额度篡改检查仍未完成。可信 fixture 直接调用 Python 控制器，不能用于生成代码。
未知真实结果和未知训练保留 unresolved/null 与预占，不恢复为失败或零分，不自动重训。

Gate 2 = blocked：实际 rootless Docker daemon 无 cgroup driver。请求 memory=64MiB/pids=16/cpu=1 后，
容器内 memory.max=34359738368、pids.max=max、cpu.max=400000 100000；分配 128MiB 成功。
因此没有宣称资源隔离生效。bwrap/unshare 的 UID map 又被只读 /proc 拒绝。
需要具有可委派 cgroup 的 Linux 隔离后端（或经过完整同契约验证的替代方案），不能仅提高内存或安装 Docker CLI 解决。
未用普通子进程冒充沙箱，未执行不可信代码。

A0/A1 可信独立运行探针、解析 HV、同成本 F 提交和反馈白名单以新增回归为证；
这些结果不替代 OS 隔离或完整 Gate 2 验收。

Gate 3 = blocked：0/24。run_m3a.py 拒绝未通过前置关卡；完整矩阵执行器尚未交付。
没有 LLM 调用，没有 RQ1/RQ2 效果结论。

## 证据与费用

registry/m3/gate1_linux.json 保存源码、依赖、环境、日志/账本哈希和每个保留故障任务摘要；
registry/m3/gate2_linux.json 保存 Docker 命令、镜像 digest、退出码及实际限制。
完整日志、模型、点和账本只保存在 ignored artifacts/m3。私有文件仍需用户另行持久备份。
Gate 1 成本合计只覆盖保留的合成进程任务；其余临时单元/预算探针单列，不称为项目历史总成本。
矩阵 F/M/E、实际/未知成本均为 0；Gate 1 故障 fixture 的未知预占不计入矩阵。

## 后续加固（2026-12-09）

1d43408 固定源码完整回归 69/69 通过（95.258 秒），摘要保留为 gate1_1d43408df92c.json。
新增 policy/prediction 计算预占账本；入口前先预占，已完成回填 process CPU，未知保留预占。
初始化/step/finalize/预测均计费，恢复不重置；计算测量超额仍待分类，不能替代 OS 强制限制。
检查点、身份和最终结果加内容校验，内存/序号被修改且校验不匹配时拒绝恢复。
这只提供可信存储损坏检测，不宣称能防御有数据库写权限的攻击者重算哈希。
完整隔离 transport、初始化中断覆盖和所有资源关联校验仍未完成，Gate 1 不升级为 passed。

## 固定源码留证结果

执行源码 `afa8decc6ed9839dfe72c4fb1159912ee5620cf0`：完整回归 **71/71 通过**。
15 个保留合成进程任务含 11 个完成任务、2 个未知真请求、2 个未知训练任务。
此批已结算逻辑 F/M/E 各 322；F 另保留 4 个预占，其中 2 个派发结果未知，2 个尚未派发。
已知实际 backend F/M/E 各 322；未知 backend F=2，M/E=0。约束服务量 C=386.4。
训练未知预占 240 秒/200 步（2 fit），不是已知实付时间或实际完成步数。
确切已知训练时间、计费 CPU 及私有账本哈希见 gate1_linux.json。
以上仅这一批保留合成任务；旧批次、临时回归、预算探针成本不合并伪称项目总消耗。

交接原始提交 69adbd9 另外以 git archive 独立重验，62/62 通过、6.866 秒，见 baseline_linux.json。
本轮 Gate 2 实测仍为 blocked，证据 gate2_linux.json。Gate 1 仍 pending，Gate 3 blocked、0/24。

## gVisor 替代方案与 Gate 1 补齐（2026-12-09）

本轮新增 `m3_isolated.py`：每个 initialize/step/finalize 创建新的 runsc 容器，
无网络、无宿主挂载、非 root、只读根、删除 capabilities/no-new-privileges；可信 bootstrap
在顶层策略代码执行前设置不可提升的 AS=512MiB、CPU=2s、NPROC=1、FD=16、文件=1MiB。
只通过有界 JSON RPC 访问预测；模型权重/账本留宿主。环境清空，禁止 import/反射/私有属性/格式串属性遍历；
确定性 RNG facade 不暴露时间或对象地址；入口之间只传显式 memory/RNG。
语言限制补充 OS 边界，不能独立构成沙箱证明。

这提供了不依赖 Docker cgroup 参数的替代方案。初步内存/CPU/fork/网络测试说明当前机器可能可用，
不能再把“没有可委派 cgroup”当作必须换机器的充分理由。Gate 2 仍须完整越权审计。

Gate 1 新增初始化实际退出/重开七窗口；操作结果及 staged memory 校验；无 pending 时的
账本/模型/观测提交位置与 checkpoint 一致性校验；恢复 attempt ID；自动源码/Python/M2 身份绑定，
隔离策略源码另行绑定。预测在独立可信 worker 中执行，硬 CPU 限额与父进程看门狗，
结果未知时保留计算/预测预占，禁止重新调用。隔离策略 CPU 由容器可信 bootstrap 回报。

正式 Gate 1 判定以新提交后 check_m3_gate1.py 的完整回归和16个留存进程任务为准，
包含完整隔离链路在服务已提交、checkpoint 未推进时退出后恢复。Gate 1 通过不授权矩阵，
Gate 2 全生命周期权限和资源审计通过前仍不得派发。
