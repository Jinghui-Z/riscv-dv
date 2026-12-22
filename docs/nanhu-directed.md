# NanHu 原生随机定向流与自检

[定向用例表](../yaml/nanhu_directed.yaml) 同时用于单项回归和大随机抽样。
要确保执行某个场景，按表中的 `test` 名称运行。要观察多种场景在随机指令中的
组合行为，运行[大随机模板](../yaml/big_random_feature_matrix.yaml)的
`nanhu_big_random_checked`。

## 场景与检查项

前四项提取了 Hypertest 的部分场景，在 SV 中随机化参数、独立计算预期值，并生成
带比较和失败分支的汇编。它们不链接 Hypertest C 桥接代码，也不需开启
`+enable_random_hypertest`。进程切换项复用原有自检。新增的 [FTQ 与 ROB 回归流](../src/riscv_checked_commit_instr_lib.sv) 可独立执行。

| 定向测试名 | SV 类 | 随机变化和检查内容 |
| --- | --- | --- |
| `nanhu_directed_forwarding` | `riscv_checked_forwarding_stream` | [重叠窄写](../src/hypertest/upstream/ai_test_cases/memblock/forward_alias/ai_micro_memblock_forward_narrow_cases.c#L241)随机选择私有区位置、64 位双字的高或低 32 位和数据。依次 SW、SH、SB，让符号位翻转，检查最新字节合并、符号扩展、零扩展、完整双字和两侧保护值。 |
| `nanhu_directed_redirect` | `riscv_checked_redirect_stream` | [分支反转](../src/hypertest/upstream/ai_test_cases/backend/micro/ai_micro_backend_it_pressure_cases.c#L622)在同一 PC 训练 4 至 16 轮后反向，随机化方向、依赖链长度、累加初值和步长。检查退出计数及寄存器、内存最终值，捕获错误路径的可见更新。 |
| `nanhu_directed_csr` | `riscv_checked_csr_stream` | [MSCRATCH 读改写](../src/hypertest/upstream/ai_test_cases/backend/spec/ai_arch_scalar_instruction_cases.c#L634)随机化初值、寄存器掩码和立即数。检查连续 CSRRW/S/C 及立即数形式的旧值、同源同目的寄存器、零掩码行为和原值恢复。 |
| `nanhu_directed_vector` | `riscv_checked_vector_stream` | [向量掩码和尾部](../src/hypertest/upstream/ai_test_cases/memblock/vector/ai_arch_vector_load_store_visible_cases.c#L1513)固定 m2、tu、mu，随机 SEW 8/16/32/64、VL、非零 VSTART、V0 和数据。比较掩码加载与存储的完整 32 字节结果，检查起始元素之前、掩码关闭和尾部元素保持，检查 V0、VL、VTYPE 和指令完成后 VSTART 清零。 |
| `nanhu_directed_process_switch` | `riscv_process_switch_stream` | [进程切换](process-switch-corners.md)在随机位置执行固定的 A→B→A 切换，检查同 VA 不同 PA、ASID 复用、定向 SFENCE、W/X 权限异常和上下文恢复。 |
| `nanhu_directed_ftq_boundary` | `riscv_checked_ftq_boundary_stream` | 在 64 字节对齐的辅助代码中，将 32 位条件分支放在 +30，将 SLLI/SRLI 放在 +60/+64。检查循环次数、路径计数、累加与高位清零。 |
| `nanhu_directed_ftq_branches` | `riscv_checked_ftq_branches_stream` | 两条分支位于 +8、+16。首条跳转时跳过第二条，64 轮独立方向序列，检查两个路径计数。 |
| `nanhu_directed_rob_walk` | `riscv_checked_rob_walk_stream` | DIVU 的商奇偶交替，分支后紧跟私有区写入与 12 至 20 条 ALU 操作。检查终值、内存和所有目标寄存器。 |
| `nanhu_directed_vector_commit` | `riscv_checked_vector_commit_stream` | 固定 VL=4 和同一掩码，依次使用 e32 m1、m2、m4，检查寄存器式 VSETVL 写 x18 和 VCPOP.M 写 x19 的结果。 |

独立用例每例配 1,000 条基础指令，无子程序。原生自检流各插入两次，进程切换插入
一次。`+no_branch_jump=1` 和 `+no_csr_instr=1` 控制外围随机指令，场景本身
仍可包含分支、CSR 操作和自检代码。基础指令数不包含这些指令及初始化、处理程序。

## 运行

在 DV 仓库根目录使用 Bash。先准备 VCS、可导入 PyYAML 的 Python 环境、
`RISCV_GCC`、`RISCV_OBJCOPY` 和 `SPIKE_PATH`。`SPIKE_PATH` 指向包含
Spike 的目录。[批量脚本](../dv_big_random.sh)会依次运行 preflight 和 `run.py`。

```bash
TESTLIST=yaml/nanhu_directed.yaml TEST=all START_SEED=20261217 ./dv_big_random.sh
TESTLIST=yaml/nanhu_directed.yaml \
  TEST=nanhu_directed_ftq_boundary,nanhu_directed_ftq_branches,nanhu_directed_rob_walk,nanhu_directed_vector_commit \
  START_SEED=20261218 ITERATIONS=2 ./dv_big_random.sh
TEST=nanhu_big_random_checked ITERATIONS=10 START_SEED=20261217 ./dv_big_random.sh
```

脚本默认编译 Sv48，设置 `CMP_OPTS=''` 可切换为 Sv39。也可以直接使用以下
Bash 函数将同一组参数传给 preflight 和 `run.py`，输出目录须全新。

```bash
run_nanhu_directed() {
  local pf="${DV_WORKFLOW_SKILL_HOME:-$HOME/.codex/skills/dv-workflow}/scripts/dv_preflight.py"
  local py="${PYTHON:-python3}"
  local -a opts=(
    --target nanhu_v5_1 --simulator vcs --steps gen,gcc_compile,iss_sim
    --iss spike --iss_timeout 600 --cmp_opts '+define+NANHU_V5_1_SV48'
    --batch_size 1 "$@"
  )
  "$py" "$pf" --repo "$PWD" "${opts[@]}" &&
    "$py" run.py "${opts[@]}"
}

# Sv48 单项
run_nanhu_directed --testlist yaml/nanhu_directed.yaml \
  --test nanhu_directed_forwarding --iterations 1 --seed 20261217 \
  --output out/nanhu_forwarding_20261217

# 按表执行所有启用的定向项，每项一个 ELF
run_nanhu_directed --testlist yaml/nanhu_directed.yaml \
  --test all --iterations 1 --start_seed 20261217 \
  --output out/nanhu_directed_20261217

# 生成 10 个不同 seed 的混合程序
run_nanhu_directed --testlist yaml/big_random_feature_matrix.yaml \
  --test nanhu_big_random_checked --iterations 10 --start_seed 20261217 \
  --output out/nanhu_checked_mix_20261217
```

验证 Sv39 时移除函数中的 `--cmp_opts '+define+NANHU_V5_1_SV48'` 并改用新输出目录。
重放时保持源码、定向表、工具链、模式、测试名、迭代数和批大小一致，使用
`--seed_yaml <原输出目录>/seed.yaml` 替换 `--seed` 或 `--start_seed`。
同一 seed 下改变候选顺序也可能改变抽样结果。

## 大随机如何选择场景

- 在 `nanhu_v5_1` 下，启用 `+enable_random_directed_instr=1` 且未显式指定
  `+directed_instr_N` 或 `+stream_name_N` 时，[run.py](../run.py) 通过
  [directed_catalog.py](../scripts/directed_catalog.py) 读取定向表，将启用项的
  主定向流类名按文件顺序去重，传给 SV。原有 loop、访存、hazard、AMO 等候选保留。
  只传类名，独立用例中的开关和密度不会覆盖大随机配置。`iterations: 0`
  的条目不参与抽样。至少保留一个启用项。
- [生成器](../src/riscv_asm_program_gen.sv)按当次程序的实际配置过滤候选。表中的
  流仅进入主程序或普通子程序。原生自检流需要单 hart RV64、M 模式、
  MPRV=0、MSCRATCH、数据页和访存，关闭裸程序、异步 IRQ/NMI 和 PMP 异常注入。
  禁止外部强制投递中断。向量流还需要 Vector 1.0、VLEN=128、ELEN≥64 和
  MAX_LMUL≥2，向量提交对照流要求 MAX_LMUL≥4。跨块流需要 RV64C 且启用压缩指令，
  ROB 回退流需要 RV64M。关闭普通分支时自动候选不含 redirect、两个 FTQ 流和 ROB 回退流。
  进程切换还要求固定 M
  启动和带 S 模式的 Sv39/Sv48。随机 boot 模板只在抽到兼容模式时纳入相应流。
  若禁用数据页或访存、只生成向量指令、开启指令错位或非法指令注入，
  自动抽样时会过滤整张定向表。
- `nanhu_big_random_checked` 默认 10,000 条基础指令，保留普通分支，总注入密度
  为每千条 8 个流。所有合格候选等权抽样，单例可能未选中某个类，也可能整块被
  前向分支跳过。`min_checked_hits: 1` 要求至少完成一次原生自检，
  进程切换和 Hypertest 的命中单独统计。
- 显式列表维持原有语义。随机模式下 `+directed_instr_0=类名,N` 的 N 是权重，
  仅在指定的列表内抽样。普通模式下 N 是每千条基础指令的插入密度。
  `+no_directed_instr=1` 会禁止注入。
- [代码与数据 PA 随机化](physical-layout.md)由 `+enable_random_phys_layout=1`
  控制。独立表、自检混跑模板和 `nanhu_big_random_boot_directed` 均已启用，
  固定入口仍为 `0x80000000`。S/U 程序沿用低虚拟地址映射，镜像必须落入
  4 MiB 窗口。地址随机化不会放宽自检流的 M 模式约束。

## 判断是否真的执行

1. 查看 `sim_*.log` 中的 UVM 统计，要求 warning、error、fatal 全为零。
   大随机可查 `Random directed instruction candidates` 和
   `Selected random directed instruction stream`。它们分别表示候选和抽样结果。
2. 在 `asm_test/` 检查对应的 `.S`、链接后的 `.o`、`.bin` 及启用地址随机化时的
   `.phys-layout.json`。原生自检流的静态标记为 `# DV_CHECKED:`。
3. [Spike 检查器](../scripts/checked_stream_validation.py)按 ELF 符号和实际提交 PC
   配对 M 模式的 begin/pass。命中 fail、区间内异常或中断、缺少配对返回、
   程序未正常写入 `tohost=1` 或完成次数低于门槛都会失败。自检失败路径写
   `tohost=3`，并为 LinkNan 准备非零 `a0` 的 XSTrap。
4. `spike_sim/*.checked-validation.json` 中的 `stream_hits` 是各类完成次数，
   `injection_hits` 按静态实例计数，`skipped_injections` 列出未到达的实例。
   `passed_partial` 表示存在跳过项，`not_reached` 表示没有完成任何一项。
   `check_primary_stream: true` 将 `min_checked_hits` 限定到独立用例声明的定向流。
   同一实例可重复完成，若要求每个实例都执行，应同时检查跳过列表为空。
   进程切换和 Hypertest 分别检查 `*.process-switch-validation.json` 和
   `*.hypertest-validation.json`。

这些结果验证软件可观察行为。判断某次 load 是否真的由特定 store 转发、
分支是否发生预测失败、后端是否产生 redirect，仍需 RTL monitor、FCOV 或波形证据。

## FTQ 和 ROB 的 RTL 检查

- 用 ELF 的 `*_entry`、`*_split` 和 `*_pair` 核对辅助代码位置。该代码通过
  `lla` 和 `jalr` 调用，对齐填充位于独立的 `.text.*` 节中。确认实际跨项融合需查看
  rename 接受的两条指令、完整 FTQ 指针及 commitType。含回绕的指针也应相邻。
- 双分支用例中检查 FTQ 发出的第二槽提交状态，跟踪相同 PC 的 TAGE 更新请求。
  首条纠正方向后，第二条可能由后续取指块重新取指。原块内未提交的槽没有有效方向。
- 对 ROB 回退，分别记录 redirect、isWalk 及有效 walk 槽。分支实际方向变化不能单独证明回退。
- 向量对照用例中的 `*_config_m*` 和 `*_pop_m*` 可用来匹配每条指令的提交 PC。
  在有效槽上，预期 `rfwen=1`、`vecwen=0`，wdest 分别为 18 和 19。
  普通 Spike 只看到指令结果，需另查 DiffTest 接口字段。向量流会恢复 v24、VL、VTYPE、
  VSTART 和 mstatus。四个流只使用现有的保存帧和私有数据区。

## 追加一个定向用例

1. 参考 [标量自检流](../src/riscv_checked_instr_lib.sv) 或
   [向量自检流](../src/riscv_checked_vector_instr_lib.sv)，派生
   `riscv_checked_<主题>_stream`，通过 UVM factory 注册。新文件在
   [riscv_instr_pkg.sv](../src/riscv_instr_pkg.sv) 中按依赖顺序 include。
2. 在 `emit_body()` 中随机化有界参数，独立计算预期值，调用 `check_gpr()`
   或跳到 `sym("fail")`。基类保存和恢复 GPR，保留 x31 作栈帧指针，x30
   用于比较。用 `sym("data")` 和 `data_size()` 声明私有数据，按需恢复 CSR、
   向量等额外状态。需要预期 trap 的场景应单独设计 handler 和验证逻辑，
   通用自检区间会拒绝 trap。
3. 用 `supports_config()` 声明硬件和配置条件。只影响自动抽样的条件放在
   `automatic_candidate()`。审核所有写地址后把类加入
   `check_restricted_directed_stream()` 的允许列表，保留严格 store 检查。
4. 在 [nanhu_directed.yaml](../yaml/nanhu_directed.yaml) 复制一个相近的独立项，
   使用唯一 `test`、`gen_test: riscv_instr_base_test`、正整数 `iterations`、
   一个 `+directed_instr_0=类名,N`（N 为正整数）、
   `check_primary_stream: true` 和正整数 `min_checked_hits`。保持 GNU 和
   Spike 启用。相同类的多个独立变体不会增加其自动抽样权重。进程切换项
   使用独立的 `min_process_switch_hits`，不设置 `check_primary_stream`。
5. 运行下方的单元测试检查注册、入池和 Spike 计数。随后跑单项和混合模板，
   核对候选、静态标记、实际命中、失败路径和不兼容
   配置下的过滤行为。新类若依赖额外的 ISA 开关，需同步配置至少一个兼容的
   大随机入口。不要将独立用例的显式列表直接复制进自动抽样模板。

```bash
python3 -m unittest scripts.tests.test_directed_catalog \
  scripts.tests.test_checked_stream_validation scripts.tests.test_physical_layout
```

## 本机验证记录（2026-12-17）

本轮在 NanHu V5.1 上使用 VCS 生成程序，GNU 工具链编译并转换镜像，
Spike 检查实际提交。共核对 29 次运行，包含兼容性复测。所有程序均进入
`main` 并写入 `tohost=1`，生成器 UVM warning、error 和 fatal 均为零。

| 配置 | 运行数 | 核对结果 |
| --- | ---: | --- |
| Sv39、Sv48 各跑一次完整定向表 | 10 | 每种模式四类新流完成 8 次，进程切换完成 1 次，无跳过 |
| Sv48 `nanhu_big_random_checked` | 6 | 每例 10,000 条基础指令，均达到最少命中数 |
| Sv48 `nanhu_big_random_boot_directed` | 5 | 实际启动顺序 U、M、S、U、M，核对了低 VA 到 PA 的对应关系 |
| Sv39 固定 M、S、U 和显式候选对照 | 4 | 各启动模式正常，显式列表只抽取指定的整数流 |
| Sv48 兼容性复测 | 4 | 进程切换、随机启动、IRQ/NMI 和 reviewed Hypertest 混跑模板均通过 |

混跑可使用以下命令重放，脚本自动创建新的输出目录。

```bash
TEST=nanhu_big_random_checked ITERATIONS=6 START_SEED=20261218 ISS_TIMEOUT=180 ./dv_big_random.sh
```

| 流 | 静态插入 | 实际完成 | 未执行 |
| --- | ---: | ---: | ---: |
| 重叠窄写与扩展 | 21 | 20 | 1 |
| 分支反转 | 37 | 32 | 5 |
| CSR 连续读改写 | 23 | 20 | 3 |
| 向量掩码与尾部 | 29 | 28 | 1 |
| 进程切换 | 21 | 15 | 6 |

混跑的 6 个代码起始页依次为 5、10、49、56、63、35，数据间隔页数为
19、1、37、1、6、31。相同参数重放后每个镜像的二进制内容和对应地址一致。
被分支绕开的块没有计入完成次数。

另对转发用例的 ELF 副本做了故障注入，将第一次比较的 BNE 反转为 BEQ。
Spike 跟踪中出现 fail 标签和 `tohost=3` 写入，runner 返回非零并留下
`status=failed` 报告。该负例单独运行，未计入上表。

本轮没有运行 DUT 或外部中断注入。向量预检提示需在 RTL 环境核对
VLEN=128、ELEN=64、MAX_LMUL=8。微架构事件和 LinkNan 的 XSTrap 处理仍需在
对应 RTL 环境确认。
