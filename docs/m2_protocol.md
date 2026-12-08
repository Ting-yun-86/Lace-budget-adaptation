# M2 实施契约 v1.0

2026-12-08。依据总体 v2.2、M1 验收结果及本对话审阅后的 M2 计划。
适用 MW7/LIRCMOP1、[0,1] 实数域、每组一个约束。M2 是可信服务；生成代码隔离在 M3 实现。

## 模型与观测

- 仅从当前运行 M1 已提交 observations 创建不可变快照，包含 F/M/E mask、实际标签和购买引用。
  未观测字段不存在；不填零、不使用预测伪标签、不读取其他运行的缓存真值。初始化未完成不可创建训练快照。
- M、E 独立网络均为 D→64→64→64→64→1，隐藏层 ReLU，线性输出；Xavier 初始化。
  回归原始有符号 g，预测 g≤0 为预测可行。输入按固定界映射到 [-1,1]；目标按当前训练标签均值/总体标准差标准化，
  scale=max(std,1e-12×max(1,|mean|))。预测不是概率，不能代替真实可行性。
- 每组不足 8 条标签返回 insufficient_data；至少 8 条且全部精确相等使用常数模型（含 0）。
- E transfer 必须显式引用当前运行的非恒定 M 神经网络，源快照不晚于目标快照。
  复制前两层并冻结，复制第三层为可训练共享层；M 辅助第四层/输出复制源模型，E 第四层/输出重新初始化。
  loss=.5×mean(L1_E)+.5×mean(L1_M)，两组分别从其已观测样本计算，因此无需完整配对，也不补标签。
  M 辅助头沿用源目标 scaler，E 使用当前 E scaler；对外发布 E 头，不自动替换 M 模型。
  常数 E 分支不要求神经 M 源；其 mode 记录请求模式，kind 明确为 constant。
- CPU、Adam lr=1e-3、固定 100 个 full-batch 更新；不早停、不选最佳 epoch、不调参。
  这是支持部分观测的 NNML 迁移适配版，不能称为原论文严格复现。

## API 与训练状态

`Surrogates(executor, seed)` 绑定唯一运行，种子与源码指纹持久化。M1 重开后必须重新附加服务才能新购标签。
`snapshot()` 返回快照 ID；`observation_snapshot(id)` 是可信审计接口，不向生成代码直接暴露数据库。
`fit_M(request,snapshot)`；`fit_E(request,snapshot,mode='independent',source_M_id=None)`。
`activate(model_id)` 显式激活，`predict(model_id,points)` 预测；训练本身不激活模型。

相同 fit ID+内容幂等；内容变化拒绝。状态为 training→registered/insufficient_data/training_failed/timeout/interrupted。
参数或无效迁移源拒绝不启动训练。新标签不改变旧模型、旧 scaler、旧预测。
初版从全部已观测组标签冷启动；不做在线增量优化或自动补购。

每运行最多 40 个接纳的 fit 请求、4000 个优化步额度；单 fit 120 秒，累计训练 600 秒。
无数据/常数模型消耗请求名额但不伪记优化步；幂等查询不消耗新名额。
神经训练在独立 spawn 子进程执行，父进程强制超时并终止进程。
启动前持久化最多 100 步和当前 deadline 的保守预留；成功后回填实际已知训练时间/步数。
超时或失败的 100 步是保守占用，不声称实际完成 100 步。计时包含子进程启动和依赖加载。
资源拒绝不替换旧模型、不自动选便宜模型。

父进程中断后 training 未决阻止继续训练或购买；`resolve_interrupted_fit(request)` 是可信恢复操作，
将其标为 interrupted，保留预留，不自动重放。该操作只能在确认旧 worker 结束后由调度器调用，M3 负责权限。
新 ID 重新训练消耗新的额度，不允许挑选恢复结果。基础设施未决不计为算法质量失败。

完整权重、辅助头、scaler、数据/代码哈希、源模型、seed、步数、环境和时间以 JSON 存入同一 FULL-synchronous SQLite 事务。
这是计划中“文件先落盘再注册”的等价原子实现：取消独立权重文件，避免文件与注册表不一致窗口；无 pickle 加载。
模型 SHA256 在读取时验证。模型与快照不跨运行复用。
训练 RNG 在子进程，预测构造网络使用 fork_rng，不推进求解器 RNG；种子不包含预算、fit ID 或无关组标签。

## M1 原子接入

完整校验请求→计算严格前缀→开启 prepare 事务→固定活动模型和已提交观测→预测请求点→
写入首购预测、joint 首购预测、命令和预算预留→事务提交→检查物理缓存/真实评价→回执与整批提交。
严格前缀计算仅依赖账本和预算，不看新标签。预测读取相同事前视图；未接纳后缀不持久化、不计诊断。
M1 `prediction_service.freeze` 为可信内部接口，不能由策略提供回调或预测值。

每个 point/group 仅首个逻辑购买冻结组预测；首次 M/E 购买同时冻结两组 joint 预测。
存 model ID、原尺度预测、判定、事前已知 mask、观测哈希与 commit sequence。
重复购买、跨运行物理缓存命中、整批恢复均不覆盖预测。缓存命中仍须先冻结，再读取缓存。
首次初始化明确为 initialization，无模型时为 no_active_model；不事后回填。
已注册模型预测异常使 prepare 回滚，不能转换为“无预测”掩盖错误。旧 M1 已有购买标为 legacy_without_forecast。
M1 未知真实请求继续默认不重放；M2 不改变其逻辑预算、物理调用、标签发布或真实档案规则。

## 误判与反馈

组 false-feasible rate = 事前预测 g≤0 且已验证 g>0 的首购数 / 事前预测 g≤0 且已验证的首购数。
分母为 0 返回 null；没有模型、预测不可行、尚未提交、未接纳后缀均不进此分母。
同时报告 verified、valid_predictions、coverage、预测可行验证数、误判数、无预测原因、pending。
默认全运行包含初始化；另报 post_initialization 分区。初始化降低覆盖率，不计为预测正确。
无活动模型的原因粒度为 no_active_model；具体 insufficient_data/训练失败等由训练账本审计，不自动归因。

joint 以首次冻结的两组预测均可行为前提，且必须两组真实标签都提交才进入分母。
只验证一组便已否定可行性的情况单独计 early_disproved_incomplete，不能混入完整验证分母。
每组误判逻辑成本 M=1/r、E=1；重复购买不重复计费。joint 与组诊断重叠，不能相加。
这些是被策略选择购买的条件统计，不代表全域准确率，也不能证明策略实际采用了活动预测。

`feedback('F0',final_hv)` 白名单仅 HV；F1 在相同 HV 上增加成本轨迹/逻辑购买/上述诊断。
M2 不计算或认证 HV；真实 HV 的可信上游负责输入。外层排名、技术错误白名单和 prompt 隔离在 M3/M5 实现。
F0/F1 内层具有相同训练、预测和标签能力，不增加 F1 调用额度；训练 loss 不进入任一反馈。
反馈导出及其哈希存账本；诊断由不可变预测表与已提交 observation 确定性派生，避免另建易失配的计数器。

## 验收和边界

单元测试覆盖部分配对、缺失字段、重复购买、分母/null/覆盖率、joint 延迟验证、初始化、严格前缀、缓存，
prepare/receipt/unknown 中断、幂等和恢复、预测失败回滚、训练 quota/timeout、源模型限制、冻结层、RNG隔离、跨预算同历史一致性。
必须同时通过 M0/M1/追溯工具回归。固定开发点 smoke 仅检查有限预测和账本一致性，不要求迁移一定优于独立模型。
公开仓库仅代码、合成测试、聚合摘要/哈希；历史点、标签、逐点预测、权重、完整 SQLite 留在 ignored artifacts。
M2 验收不等于 RQ1/RQ2 结果；后续 M3→M3a→M4/M5，不启动正式优化实验。

环境依据：PyTorch 2.10 支持 Python 3.14，见 https://pytorch.org/blog/pytorch-2-10-release-blog/ 。
主依赖锁定 torch==2.10.0+cpu；所有实际传递依赖须由运行环境 freeze 清单记录。
