# NanHu 代码和数据物理地址随机化

在 [NanHu 定向用例](../yaml/nanhu_directed.yaml) 或[大随机用例](../yaml/big_random_feature_matrix.yaml)的 `gen_opts` 中使用
`+enable_random_phys_layout=1`。生成器默认关闭该选项。以下示例适用于
固定 M 启动。

```yaml
gen_opts: >
  +boot_mode=m
  +enable_random_boot_mode=0
  +enable_random_phys_layout=1
  +restrict_store_to_data=1
```

[大随机模板](../yaml/big_random_feature_matrix.yaml)中的
`nanhu_big_random_boot_directed` 同时抽取 M/S/U 启动模式和物理地址。
自行配置时移除固定 `+boot_mode=m`，采用下面的选项。

```yaml
gen_opts: >
  +enable_random_boot_mode=1
  +enable_random_phys_layout=1
  +enable_page_table_exception=0
  +restrict_store_to_data=1
```

要单独观察 S 或 U 模式，用 `+boot_mode=s` 或 `+boot_mode=u` 替换
`+enable_random_boot_mode=1`。

在仓库根目录使用 [dv_big_random.sh](../dv_big_random.sh) 运行 M/S/U 随机模板。
该脚本会先执行同参数 preflight，通过后运行生成器、GNU 编译和 Spike。

```bash
TEST=nanhu_big_random_boot_directed ITERATIONS=10 START_SEED=20261217 ./dv_big_random.sh
```

## 地址范围和启动流程

现有 LinkNan 加载器仍从 `0x80000000` 加载整个 `.bin`。保持复位 PC 和
ELF 入口 `_start` 不变，不要按随机地址另行搬运镜像，也不要裁掉前导部分。

| 对象 | 物理地址 |
| --- | --- |
| `.dv_boot` 的 `_start` | 固定 `0x80000000`，使用原有 hart 分发代码跳到 `h0_start` |
| `.text` 的 `h0_start` | `0x80000000 + text_page × 4096`，范围为 `0x80001000` 至 `0x80040000` |
| `.dv_store_data` | 所有正常代码和 `.text.*` 结束后，向上对齐到 4 KiB，再加 `data_gap_pages × 4096` |
| 数据和栈 | `region_0`、`region_1` 和 `amo_0` 随数据段移动。后续普通数据、寄存器转储区、栈等由链接器依次排放 |
| M 模式镜像上界 | `_end <= 0x88000000`，为 Hypertest 固定物理页保留空间 |
| S/U 模式镜像上界 | `_end <= 0x80400000`，将代码、数据、页表和栈限制在已有的 4 MiB 映射窗口内 |

每次生成一个程序，SV 生成器会独立抽取 `text_page` 和 `data_gap_pages`，
两者均为 1 至 64 的整数。两次抽样最多引入 512 KiB 偏移，实际二进制大小
还受链接对齐、指令量、数据和定向场景影响。代码与数据的间距可以变化，
页面内偏移与各个数据区的相对次序保持稳定。不同 seed 允许重复抽到相同页。

## 约束

- 要求 RV64、单 hart、Sv39 或 Sv48、MPRV=0、有数据页，关闭裸程序模式、
  PMP 和页表异常注入（`+enable_page_table_exception=0`）。选择随机启动时，
  应为 S/U 的镜像上界预留空间，超出上界时减少基础指令数或定向流密度。
- 在 M 模式下，默认主程序直接使用物理地址。S/U 模式沿用启动页表的低
  虚拟地址映射，普通程序的 `PA = 0x80000000 + VA`。例如 ELF 中 `main`
  位于 `0x80021080`，S/U 模式下对应的提交 PC 为 `0x21080`。M 模式的
  启动代码、异常处理入口仍需按其物理地址查看。
- 地址随机化不改变定向场景的特权级要求。[进程切换](process-switch-corners.md)
  仍要求固定 M 启动，并在场景内部切换独立页表。
- CPU 复位地址、设备 MMIO、外部签名区、Hypertest 用例内部写死的地址和
  自定义页表映射不随链接位置调整。接入新的固定地址场景前须检查占用区间。
- 此选项调整链接布局。限制运行时写入仍需显式选择
  [store 约束](restrict-store-to-data.md)。使用源码桥接的 Hypertest 时，
  可用 `+restrict_generated_store_to_data=1` 约束 DV 自生成的访存，
  导入代码自身的写入需另行审核。

## 验收和复现

按[定向用例运行步骤](nanhu-directed.md#运行)执行 preflight 和 `run.py` 时保留 `--steps gen,gcc_compile,iss_sim --iss spike`。
每个启用随机布局的程序会在 `asm_test/` 生成同名前缀的
`*.phys-layout.json`。其中 `text_page` 和 `data_gap_pages` 记录抽样值，
`physical_addresses` 记录 ELF 中的实际地址，`binary_bytes` 记录原始镜像大小。
`translated_boot` 表示是否使用 S/U 启动页表。`image_limit` 是当次生成实际采用的
镜像上界。随机 boot 时以每个 ELF 的这两个字段判断地址范围。
链接器检查加载入口、偏移范围、数据区和镜像边界。生成器在 objcopy 后核对
ELF 入口、可加载段物理地址、权限及 `.bin` 中对应偏移的字节。

重放时沿用原有生成器版本、配置、工具链、`seed.yaml`、测试名、迭代数和
batch 大小。汇编头部的 `__dv_text_page` 和 `__dv_data_gap_pages` 为绝对符号，
相同 `.S` 在相同环境下重新链接无需重新抽样。检查两个程序的 JSON 即可区分
代码起点、间距和因程序长度变化引起的数据地址变化。Spike 结果仍需结合
RTL 实际执行 PC 和访存监测才能确认 DUT 命中的地址。
