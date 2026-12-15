# AlphaFold 3 使用指南（Donau 集群）

在登录节点通过 SSH 操作，计算交给 Donau。第一次使用可直接看 [方式二](#tui)，用项目自带的 37aa_2JO9 示例熟悉界面。下面三个入口任选一个，避免重复提交。

| 使用场景 | 入口 | 提交成功后去哪里看 |
| --- | --- | --- |
| 已有 AF3 JSON，希望指定并行配置 | [BH 脚本](#bh) | 用 lx-run 查状态和日志 |
| 希望自行维护 Donau 脚本 | [HW 脚本](#hw) | 在提交目录看日志和 output/ |
| 希望在终端中填写表单、管理作业 | [af3-tui](#tui) | 进入「作业列表」 |

文中 `q_app_cache` 是示例队列，提交前换成账号有权使用的队列。输入和权重须能从计算节点读取，工作目录须可写。每次运行用独立目录，保留提交返回的作业 ID。以下命令使用 Bash。

## 方式一　脚本提交

<a id="bh"></a>

### 1.1 BH 版（af3/1.0_eap261211）

**第 1 步　加载模块并准备工作目录。** 在同一个登录终端依次执行本节命令。重新登录后需重新加载模块。

```bash
source /usr/share/Modules/init/bash
module use /work_ssd/software/modulefile/app/vbaseapp
module load af3/1.0_eap261211
export AF3_LX_QUEUE=q_app_cache
install -d -m 700 "$AF3_WORK"
command -v af3-submit
```

**第 2 步　选择输入。** 首次使用可直接选发行版附带的示例。换用自己的文件时，将第一行改为实际 JSON 的绝对路径。确认能列出文件后继续。

```bash
INPUT="$AF3_INPUT_DIR/740aa_4A5S.json"
OUT="$AF3_WORK/740aa-8r-$(date +%Y%m%d-%H%M%S)"
ls -lh "$INPUT"
echo "$OUT"
```

直接推理需要已包含多序列比对（MSA）和模板信息的 AF3 JSON。只有原始序列时，可按下方「原始输入」步骤先预处理。BH 默认使用发行版共享的 `model.safetensors`。如需自备权重，用 `AF3_MODEL_DIR` 指向获授权的 safetensors 文件或所在目录。

**第 3 步　预览资源，再正式提交。** 第一条命令仅检查请求。核对队列、输入、输出目录及资源后执行第二条，记下返回的 job_id。

```bash
af3-submit 8r "$INPUT" "$OUT" --dry-run
af3-submit 8r "$INPUT" "$OUT"
```

配置名是第一个参数。切换配置时同步修改预览和提交命令，并换用新输出目录。

| 配置 | 节点数 | 每节点内存请求 | 用途 |
| --- | ---: | ---: | --- |
| 8r | 1 | 280 GiB | 本节示例 |
| 8r-dp | 1 | 500 GiB | 较大输入 |
| 16r | 1 | 420 GiB | 单机 16 rank |
| 2x8r | 2 | 500 GiB | 双节点 MPI，需支持 HMPI/PMIx |
| prepare | 1 | 96 GiB | 只做数据预处理 |

**第 4 步　查询作业。** 将示例数字换成实际 ID。作业完成后在第 2 步打印的目录下查找结果。

```bash
JOB_ID=123456
/usr/bin/python3 -I "$AF3_RELEASE/tools/lx-run" --on-login status "$JOB_ID"
/usr/bin/python3 -I "$AF3_RELEASE/tools/lx-run" --on-login logs "$JOB_ID"
find "$OUT" -type f \( -name '*model.cif' -o -name '*ranking_scores.csv' \)
```

**原始输入（可选）**　若已有预处理 JSON，跳过本段。否则在第 1 步后，把 RAW 换成原始 AF3 JSON 的绝对路径，确认有数据库读取权限，再提交预处理。

```bash
RAW=/path/to/raw_input.json
DB=/home/share/shenchao_common/zhuyuan_share/projects/alphafold3-tui-for-donau/resources/public_databases
PREP="$AF3_WORK/prepared-$(date +%Y%m%d-%H%M%S)"
af3-submit prepare "$RAW" "$PREP" "$DB"
```

按第 4 步查询预处理作业。成功后运行 `find "$PREP" -name '*_data.json'`，将找到的对应文件完整路径填入第 2 步的 INPUT，再执行第 3、4 步。预处理和推理各有一个作业 ID。

<a id="hw"></a>

### 1.2 HW 版（AlphaFold3/1.0）

**第 1 步　创建并进入个人作业目录。** 下面沿用 HSA 单体示例的脚本结构，改用共享项目中的 37aa_2JO9 输入和 HW 权重，便于其他账号复现。每次执行都会创建一个新目录。

```bash
PROJECT=/home/share/shenchao_common/zhuyuan_share/projects/alphafold3-tui-for-donau
RUN=$(mktemp -d "$HOME/af3-hw.XXXXXX")
cd "$RUN" || exit 1
pwd
mkdir input
cp "$PROJECT/example/37aa_2JO9/37aa_2JO9.json" input/job.json
ls -lh input/job.json "$PROJECT/resources/model/af3.bin.zst"
```

记下 pwd 打印的目录。换用自己的输入时，把 cp 的源文件换成已准备好的 HW 兼容 JSON，目标仍为 `input/job.json`。原 HSA 示例显式设置了 `unpairedMsa: ""`、`pairedMsa: ""` 和 `templates: []`，日志显示跳过搜库。若希望从序列自动搜库，可使用方式二手动录入。

**第 2 步　保存脚本。** 在当前目录执行 `vi job_run.sh`，按 i，粘贴下方完整脚本。修改 `#DSUB -q` 后按 Esc，输入 `:wq` 并回车保存。示例申请 1 个节点、576 个核。

```bash
#!/bin/bash
#DSUB -n af3
#DSUB -q q_app_cache
#DSUB -N 576
#DSUB -nn 1
#DSUB -o af3test_out_%J.log
#DSUB -e af3test_err_%J.log

set -e
module use /work_ssd/software/modulefile/modules
module load AlphaFold3/1.0

JSON_PATH="$PWD/input/job.json"
OUTPUT_DIR="$PWD/output"
MODEL_DIR=/home/share/shenchao_common/zhuyuan_share/projects/alphafold3-tui-for-donau/resources/model
export TMPDIR="$PWD/local_af3_tmp"
mkdir -p "$OUTPUT_DIR" "$TMPDIR"
ulimit -s unlimited
ulimit -l unlimited || true

time -p run_alphafold \
    --cpu_device=localhost:0 \
    --json_path="$JSON_PATH" \
    --model_dir="$MODEL_DIR" \
    --output_dir="$OUTPUT_DIR"
```

MODEL_DIR 指向含 `af3.bin.zst` 的目录。原脚本的 `../dist` 依赖目录布局，复制脚本后容易失效。临时目录使用绝对路径，避免运行环境把相对路径解析到根目录。

**第 3 步　检查并提交。** 确保当前目录下同时有 job_run.sh 和 input/。语法检查没有报错后执行 dsub，记下返回的作业 ID。请勿在登录节点直接运行计算脚本。

```bash
bash -n job_run.sh
dsub --script job_run.sh
```

**第 4 步　查状态和结果。** 把 123456 换成实际 ID。排队时日志可能尚未生成。作业开始后在提交目录执行 tail，按 Ctrl+C 结束跟踪，作业会继续运行。

```bash
JOB_ID=123456
djob -J "$JOB_ID"
tail -f "af3test_out_${JOB_ID}.log"
```

失败时查看 `af3test_err_<作业ID>.log` 和标准输出末尾。完成后执行 `find ./output -name '*.cif'`。结果子目录通常按 JSON 中的 name 命名。


<a id="tui"></a>

## 方式二　使用 af3-tui 终端交互界面

通过 SSH 登录后即可使用，界面直接显示在终端中。可用鼠标点击按钮，也可用 Tab 和 Shift+Tab 移动焦点，用方向键选择、回车确认。窗口显示不全时可放大终端或滚动页面。

### 2.1 安装和启动

1. 在登录节点检查 Python 和架构。项目要求 Python 3.9 及以上，当前离线包中的 pydantic_core 对应 **CPython 3.9、aarch64**，建议使用该组合。Python 需带 venv 模块。

```bash
python3 --version
uname -m
cd /home/share/shenchao_common/zhuyuan_share/projects/alphafold3-tui-for-donau
./install.sh
```

2. 看到 `Installed af3-tui at ...` 后，在当前终端执行以下命令。最后一条打开主界面。

```bash
export PATH="$HOME/.local/bin:$PATH"
command -v af3-tui
af3-tui
```

3. 以后登录直接运行 `af3-tui`。安装器将启动器放在 `~/.local/bin/af3-tui`，在 `~/.af3_tui/venv` 创建独立环境，从项目的 `.offline-wheelhouse` 安装依赖。启动器会读取共享项目，请保持该目录可访问。更新时回到同一目录重新执行 `./install.sh`。

### 2.2 准备输入（任选一种）

**A. 导入已有 JSON，推荐首次使用**

1. 点击「导入 JSON」。本例选择默认格式「run_alphafold.py」。若文件来自 AlphaFold Server，选择「alphafold server」。
2. 在「JSON 文件路径」粘贴下方集群路径，不加引号。若用个人文件，先将文件和引用的附件放到集群可读目录。

**路径补全**　在「JSON 文件路径」输入目录或文件名的前几个字符。光标停在末尾时，按 Tab 或右方向键（→）接受灰色提示。若提示的路径不对，继续输入几个字符缩小匹配范围。

```text
/home/share/shenchao_common/zhuyuan_share/projects/alphafold3-tui-for-donau/example/37aa_2JO9/37aa_2JO9.json
```


![选择 JSON 格式并填写路径](af3-shots/import.png)

*图 1　选择 JSON 格式并填写路径。图中从项目根目录启动，其他目录请使用上方绝对路径。*

3. 点击「导入」。在实体列表选中蛋白质，核对序列和拷贝数。示例已包含 MSA。若导入的是多个作业，先核对界面提示的作业数，避免误提交整个批次。
4. 继续第 2.3 节。若只想先保存输入，点击「保存草稿」。


![导入后的主界面](af3-shots/editor.png)

*图 2　导入后的主界面。左侧选中链 A，右侧核对拷贝数和序列。手动录入也使用这个编辑区。*

**B. 手动录入序列**

1. 如果界面恢复了上次草稿，先确认是否需要保留，再按需点击「重置输入」。
2. 点击「新建实体」，将「实体类型」设为「蛋白质」，「拷贝数」填 1。在右侧序列框粘贴纯序列或 FASTA。例如可以使用与上面相同的 37 个残基。

```text
GAMGPLPPGWEKRTDSNGRVYFVNHNTRITQWEDPRS
```

3. 单体可直接进入下一步。相同链重复出现时调整拷贝数，不同链分别点击「新建实体」填写。DNA、RNA 按 5′ 到 3′ 方向输入。添加配体时选择 CCD 组分或 SMILES，添加离子时选择对应的离子 CCD。
4. 只有序列时保留自动搜索设置。已有 A3M 文件时，选中蛋白质，打开「实体选项」→「自定义 MSA」→「使用本地 A3M 文件」，填写 paired 和 unpaired 文件路径并保存。结构模板在「实体选项」→「模板搜索」中配置。手动输入序列不会自动带入示例 JSON 中的 MSA 和模板。

### 2.3 检查设置并提交

1. 首次使用可打开「设置」，检查「Donau 资源」中的队列。使用站点默认资源时，模型目录、完整数据库目录和分片数据库目录留空即可。若之前手动指定过权重，切换版本时检查格式是否匹配。改完点击「保存修改」。

![在「设置」中核对 Donau 队列，向下滚动可找到「保存修改」](af3-shots/settings.png)

*图 3　在「设置」中核对 Donau 队列，向下滚动可找到「保存修改」。*

2. 回到主界面，点击「检查并提交」。此时仍可点击「取消」返回编辑。
3. 在提交预览页完成以下检查，再点击「提交到 Donau」。

> **提交前请确认这三项**
>
> - **修改队列名**。将「队列」中的示例值 `q_app_cache` 改为本账号有权使用的队列名。
> - **选择提交脚本版本**。在「AF3 执行脚本版本」下拉框中选择 `bh`（默认）或 `hw`。
> - **需要自动搜库时，建议开启「分片搜索」**。如果蛋白质或 RNA 链需要自动搜索 MSA，预览页会显示该开关。

| 界面字段 | 首次运行建议 |
| --- | --- |
| 作业名称 | 填 `demo_37aa`，避免使用路径分隔符 |
| 队列 | 填本账号有权限的队列，不可留空 |
| AF3 执行脚本版本 | 默认 bh，使用 HW 时手动选 hw。这里选择计算后端，JSON version 表示输入格式版本 |
| Seed 数量、随机种子 | 首次设 1。自动开启时由程序生成。固定种子时关闭自动并填整数，如 1。手动填 1,2 时数量设为 2 |
| 分片搜索 | 需要自动搜索 MSA 时建议开启 |
| 输入概览 | 核对链 ID、类型、拷贝数、残基数、MSA 和模板状态 |


![提交预览](af3-shots/review.png)

*图 4　提交预览。图中选择 bh，固定种子为 1。此示例已提供 MSA，因此没有显示「分片搜索」开关。*

4. 点击一次「提交到 Donau」，等待进入「作业列表」。记录作业 ID。若显示提交失败，按提示检查队列或输入。两个版本均由界面生成脚本，按需在同一作业内先搜库再推理，无需另行提交 BH 的 prepare 作业。

### 2.4 看进度、取结果和复用作业

1. 重新登录后运行 `af3-tui`，点击「作业列表」。按名称搜索或按状态筛选，在左侧选中作业，点击「刷新状态」。右侧查看状态、日志和详情。排队或刚提交时可能暂时没有日志。
2. 作业结束后查看日志末尾的 `AF3 timing`。其中 search、inference 和 total 分别记录搜索、推理及合计耗时。跳过的阶段显示 `-`。结合 status 和结果文件确认是否成功。
3. 结果可用时点击「导出 ZIP」，按界面提示记录压缩包路径。需要在个人电脑上查看时，通过 SFTP 下载该文件。
4. 要基于旧作业修改输入，选中记录后点击「预备提交」，修改并重新检查。需要终止运行时使用「停止」。从历史列表删除记录会保留磁盘文件。

每次提交默认在 `~/.af3_tui/jobs/` 下生成独立目录。进入对应时间和作业名的目录，可查看以下文件。

| 文件或目录 | 内容 |
| --- | --- |
| `input/` | 本次输入 JSON |
| `job_run.sh`、`meta.json` | 实际提交脚本、作业 ID 和运行配置 |
| `af3_out_<作业ID>.log`、`af3_err_<作业ID>.log` | 标准输出和错误日志 |
| `output/` | 计算结果 |

## 结果与常见问题

在结果目录中，先找名称以 `model.cif` 结尾的结构文件和以 `ranking_scores.csv` 结尾的排名表。任务目录下的最佳结构和各 seed、sample 子目录中的候选结构应区分查看。只有预处理 JSON 时，请确认推理阶段是否已运行。

| 现象 | 处理方法 |
| --- | --- |
| 安装时提示找不到匹配的 pydantic_core | 检查 Python 版本和架构。若已安装匹配的解释器，可在首次安装时运行 `PYTHON=python3.9 ./install.sh`。已有 venv 会被复用，可用 `~/.af3_tui/venv/bin/python --version` 检查实际版本 |
| 找不到 af3-tui 命令 | 直接运行 `~/.local/bin/af3-tui`。若可启动，按 2.1 节更新当前终端的 PATH |
| 导入 JSON 失败 | 检查格式选项、集群文件路径、读取权限和外部引用文件 |
| 提交后未看到结果 | 先用作业 ID 确认是否仍在排队。失败时查对应日志，核对队列、模型格式和输出目录权限 |
| HW 提示临时文件创建失败 | 检查提交目录的剩余空间和写权限，确认 TMPDIR 是可写的绝对路径 |

## 集群参考文件

- BH 发行版说明位于 `/work_ssd/software/soft/app/vbaseapp/af3/1.0_eap261211/README.md`。
- HW 原始示例位于 `/home/share/zhuyuan/c2_tests/AF3_test/cases/01_hsa_monomer/job_run.sh`。
- 界面安装与作业模板见 [install.sh](../install.sh)、[BH 模板](../templates/bh_version/job_run.sh.j2) 和 [HW 模板](../templates/hw_version/job_run.sh.j2)。
