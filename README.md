# LACE Budget Adaptation

异构昂贵约束多目标优化的 LLM 自动算法设计工作区。

**2026-12-21 复核（UTC）**　[GG 压力切换与新种子结果](docs/experiments/graded-evaluation-v1/gg-timing-results.md)已核验 192 条轨迹、576 个实付节点。新种子的开减关均差从 150 的 +0.011050 变到 320 的 −0.015376。保留全关作为 320 候选基线和全开低预算对照。

**2026-12-21 登记**　[GG 压力切换实验](docs/experiments/graded-evaluation-v1/gg-timing-execution.md)以全关为实付 320 的候选基线，保留 150 低预算对照。复用 48 条已封存轨迹，新增 144 次开发求解，分开检验前期选择的延续影响和后期继续施压的作用。

**2026-12-21 复核（UTC）**　[固定实付成本实验](docs/experiments/graded-evaluation-v1/equal-cost-results.md)完成 96 次求解和 288 个支付节点的独立回放。实付 320 时，关闭供给压力使 SS、GG 平均效用分别提高 0.031786、0.013149。GG 在 150 时方向相反。结论限于两道开发题和两套冻结规则。

**2026-12-20 登记**　[固定实付成本下的供给压力对照](docs/experiments/graded-evaluation-v1/equal-cost-execution.md)预列 96 次本地求解。在 12 个新开发种子上比较实付 150、300 和 320 时的可行超体积，主节点为 320。继续使用两套冻结规则，不发起模型请求。

**2026-12-20 进度**　[80 次消融与同价复核](docs/experiments/graded-evaluation-v1/knockout-results.md)全部完成。按同一任务最后一个实付成本相同的节点，关闭供给压力后，GPT 与结构变异规则的平均效用分别提高 0.040240 和 0.012754。匹配节点随路径而变，两道题均已用于开发。正式样本仍为 0。

参见[四组原规则对照](docs/experiments/graded-evaluation-v1/cross-results.md)和[换点回放](docs/experiments/graded-evaluation-v1/cross-mechanisms.md)。

当前按[分级评估实验计划 v1.1](docs/experiments/graded-evaluation-v1/README.md)推进。[Linux 工程验收](docs/m3a_report.md)通过 24 项，[机制先导](docs/experiments/graded-evaluation-v1/pilot-results.md)通过 32 项。[GPT 与结构变异的双臂演练](docs/experiments/graded-evaluation-v1/rehearsal-results.md)已完成 88 次求解和 6 次 GPT 提议。技术检查通过，正式样本为 0。下一步见[校准前的可行性检查](docs/experiments/graded-evaluation-v1/calibration-readiness.md)。

运行 `python -m scripts.rehearsal_public` 与 `python -m scripts.rehearsal_diagnostics` 可离线复算[演练汇总](registry/graded/rehearsal-v1.1)中的选型、费用、配对差和换点计数。两道模拟测试题都曾参与开发，不能据此推断对未知题族的优势。

运行 `python -m scripts.graded_public` 可从[公开表](registry/graded/pilot-v1.1)复核 640 轮决策的汇总、费用与先导放行条件。参见[研究定位与文献核查](docs/experiments/graded-evaluation-v1/related-work.md)。

运行 `python -m scripts.graded_gpt --offline` 可复核合成规则，无需密钥或联网。仅在保存原始私有回执的本地目录中使用 `--verify`。请勿提交密钥、原始回执、模型、封闭题库或正式验证与测试反馈。

## 目录

- `docs/plan_v2.2.md`：总体研究协议。
- `docs/worklog.md`：工作记录与验证结果。
- `configs/`：可版本化配置，示例不代表正式冻结值。
- `src/`：后续模块源码。
- `scripts/trace_run.py`：创建运行清单、封存账本与结果指纹。
- `tests/`：追溯工具测试。
- `runs/<run_id>/`：小型运行清单、预算账本和结果；完成后单独提交。
- `artifacts/`：不进入 Git 的大文件，后续通过持久存储 URI 和 SHA256 引用。

## 开发与实验流程

1. 使用 Python 3.14，安装 `python -m pip install -r requirements-m2.txt`，修改模块后运行 `python -m unittest discover -s tests -v`。
2. 更新工作日志，提交源码和配置。实际运行前工作树必须干净。
3. `python scripts/trace_run.py start --config configs/example.json --seed 17`
4. 在输出的运行目录填写 `ledger.jsonl` 和 `result.json`。本命令不自动运行实验，不生成真实账本。
5. `python scripts/trace_run.py seal --run-id <run_id> --status completed`
6. 审查数据后，将该运行目录及工作日志提交，推送到 GitHub。

运行清单保存源码提交 SHA、配置 SHA256、种子、Python/平台、起止时间和结果文件 SHA256。结果提交通过 manifest 指向运行时的源码提交，避免把结果提交本身误记为源码版本。

`completed` 只表示记录封存状态，不代表科学验收通过。算法失败使用 `algorithm_failed`，基础设施未决使用 `unresolved`，二者不能混同。运行工具目前按单写入者使用，不是并发评价执行器；完整计费、恢复和预算防超支将在 M1 实现。

不要提交密钥、原始大数据或模型权重。脱敏后的提示与响应在后续设计模块纳入版本化记录。GitHub 仓库承载协作与追溯；昂贵优化实验的云端计算资源需另行配置。

