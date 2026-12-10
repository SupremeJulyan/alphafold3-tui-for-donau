# AlphaFold 输入 JSON 字段清单与 af3-tui 补充计划

核对日期：2026-12-09。本文依据本机已部署的解析器源码整理，面向 af3-tui 后续设置补充；不是按最新上游文档推测的字段集合。字段区分“解析器可读取”和“TUI 能保留并写回”。本次仅整理文档，不改变模型或界面。

## 1. 输入入口与版本范围

用户所指的 `run_alphafold.py --input`，在已核对部署中实际对应以下入口：

| 环境 | 输入入口 | 原生 alphafold3 JSON 版本 |
| --- | --- | --- |
| HW：AlphaFold3/1.0-hpckit26.1.RC1 | `run_alphafold --json_path=job.json`；目录用 `--input_dir=DIR`；源码脚本也是这两个参数 | 1、2 |
| BH：af3/1.0_eap261127 | 源码脚本 `scripts/run_alphafold.py --json_path=job.json`；提交适配器使用 `--input-json job.json` | 1、2、3、4 |

这里整理的是分子输入 JSON，不是 BH 的 TOML 配置，也不是命令行参数 JSON。迭代次数、采样数、CPU 数、数据库路径、模型目录、队列等运行设置不属于这个 JSON。

源码依据（以下缩写均为本机绝对路径）：

- **HW_ROOT**：`/work_ssd/software/soft/app/vbaseapp/AlphaFold3/1.0-hpckit26.1.RC1/src/af3_repo`。
- **BH_ROOT**：`/work_ssd/software/soft/app/vbaseapp/af3/1.0_eap261127/af3-torchneo`。
- 两版：`<ROOT>/src/alphafold3/common/folding_input.py` 的 `Input.from_json`、各链的 `from_dict`、`_read_file`、`_validate_user_ccd_keys`。
- BH：`<BH_ROOT>/src/alphafold3/data/pipeline.py` 的蛋白质/RNA MSA 与模板处理分支。
- 项目：[models.py](../src/af3_tui/backend/models.py)、[json_builder.py](../src/af3_tui/backend/json_builder.py)、[entity_options.py](../src/af3_tui/screens/entity_options.py)、[script.py](../src/af3_tui/backend/script.py)。

两版均检查顶层及链对象的未知字段，不能把自定义 UI 状态随意写进分子 JSON。BH 还检查模板对象未知字段。下表列“推荐类型/约束”，部分旧解析器的类型校验比推荐规则宽松，TUI 不应依赖宽松行为。

版本选择注意：当前源码主要检查版本是否在支持集合中，并未逐字段严格限制引入版本；不能据此认定较旧外部版本也支持这些字段。当前 TUI 使用 MSA/mmCIF 路径时至少写 v2；BH 的 description/userCCDPath 应作为独立兼容能力处理。BH 的 `to_json()` 会写 v4，HW 不接受该版本；BH 搜库产物若回到 HW，应做显式兼容转换，不能只改版本数字。

## 2. 顶层：作业与化学结构

原生格式是单个对象。

| JSON 路径 | 推荐类型 | 必填 / 缺省行为 | 含义与约束 | HW | BH | 当前 TUI |
| --- | --- | --- | --- | --- | --- | --- |
| `dialect` | string | 必填 | 固定 `"alphafold3"` | 支持 | 支持 | 已读写 |
| `version` | integer | 必填 | 见版本表 | 1–2 | 1–4 | 默认 1；路径字段自动升至至少 2；尚无完整版本兼容策略 |
| `name` | string | 必填 | 非空；清理后需含有效文件名字符；推理端处理空格及特殊字符 | 支持 | 支持 | 已读写，但 TUI 会清理/截断名称 |
| `modelSeeds` | integer[] | 必填，至少一个 | 每个种子对应一次模型执行；解析器用 int 转换；不等于 diffusion sample 数 | 支持 | 支持 | 已读写；创建时空列表自动生成种子 |
| `sequences` | object[] | 必填 | 每项仅一个分子类型；运行时至少一条链 | 支持 | 支持 | 已读写 |
| `bondedAtomPairs` | atomPair[] 或 null | 可省略；null/[] 表示无显式键 | 共价键，包括跨链键和配体组分间的键，见第 7 节 | 支持 | 支持 | **未建模，导入后丢失** |
| `userCCD` | string 或 null | 可省略 | 内嵌 CIF 文本，自定义化学组分；不是 JSON 对象 | 支持 | 支持 | **未建模，导入后丢失** |
| `userCCDPath` | string | 可省略 | 自定义 CCD 文件；与 userCCD 二选一 | 不支持 | 支持 | **未建模，导入后丢失** |

种子范围应在设置设计时同时考虑后端执行限制；当前输入解析器未在此处统一校验数值上下界，不应把 TUI 随机种子生成范围当成格式本身的限制。

## 3. sequences：类型、链 ID 与拷贝

每项只能是 `{"protein": {...}}`、`{"rna": {...}}`、`{"dna": {...}}`、`{"ligand": {...}}` 四种之一。原生格式没有独立的 ion、ccd_code 类型；离子以 ligand + ccdCodes 表示。

| 字段 | 适用类型 | 推荐类型 | 规则 |
| --- | --- | --- | --- |
| `id` | 四种类型 | string 或非空 string[] | 必填；用 A、B、AA 等大写字母 ID；全作业展开后唯一 |
| `description` | 四种类型 | string | 可选描述；BH 支持，HW 不接受；当前 TUI 未保存 |

`id: ["A", "B"]` 表示两条内容相同的链，不是一个多组分配体，也不是配体内残基编号。原生格式没有 `copies` 或 `count` 字段。

当前 TUI 把 ID 列表转成 copies，写回时重新生成链 ID，**不会保留输入的原始 ID**。在支持 bondedAtomPairs 前必须先解决 ID 的稳定保存和重命名联动，否则键会指向错误链。

## 4. protein：蛋白质、MSA、结构模板

以下路径均位于 `sequences[].protein`。

| 字段 | 推荐类型 | 必填 / 默认 | 含义与约束 | 当前 TUI |
| --- | --- | --- | --- | --- |
| `id` | string / string[] | 必填 | 见第 3 节 | copies 转换，原 ID 不保留 |
| `sequence` | string | 必填 | 单字母序列，无空白；建议标准大写氨基酸 | 已支持；TUI 比解析器更严格 |
| `description` | string | 可选 | BH 专属描述 | 未支持 |
| `modifications` | object[] | 省略为 [] | 翻译后修饰，见下表；不要用 null 代替空列表 | 已支持 |
| `unpairedMsa` | string / null | 缺省 null | A3M 内容；空字符串表示显式空 MSA | 已读写 |
| `unpairedMsaPath` | string | 可选 | A3M 文件路径；与 unpairedMsa 二选一 | 已读写 |
| `pairedMsa` | string / null | 缺省 null | 配对 A3M 内容；空字符串表示显式空 MSA | 已读写 |
| `pairedMsaPath` | string | 可选 | 配对 A3M 文件路径；与 pairedMsa 二选一 | 已读写 |
| `templates` | object[] / null | 缺省 null | null 自动搜索；[] 显式不用模板；非空列表提供自定义模板 | 已读写，有模板编辑入口 |

### 4.1 蛋白质修饰对象

| 路径 | 类型 | 规则 |
| --- | --- | --- |
| `modifications[].ptmType` | string | 必填；修饰残基 CCD 编码，如 SEP；原生格式不要 CCD_ 前缀 |
| `modifications[].ptmPosition` | integer | 必填；**1 起始**；1 ≤ position ≤ 序列长度 |

修饰位置引用原始单字母序列位置。原生解析器通常将未知蛋白质残基映射成 X；当前 TUI 禁止 B/J/O/U/X/Z，这属于 TUI 输入策略，不是输入解析器全部限制。

### 4.2 模板对象

| 路径 | 推荐类型 | 规则 |
| --- | --- | --- |
| `templates[].mmcif` | string | mmCIF 内容；与 mmcifPath 二选一 |
| `templates[].mmcifPath` | string | mmCIF 文件路径，支持相对路径，见第 8 节 |
| `templates[].queryIndices` | integer[] | 必填；查询序列残基索引，**0 起始** |
| `templates[].templateIndices` | integer[] | 必填；与 queryIndices 逐项对应，模板残基索引，**0 起始** |

模板应只有一条蛋白质链；非空映射列表等长，索引非负且在对应序列范围内。解析器使用 zip 构建映射，重复查询索引可能被覆盖、不同长度可能被截断，TUI 应主动拒绝。当前 TUI 校验映射非空、等长、查询索引范围，但不能仅凭输入列表验证模板真实序列范围。解析器类注释提到最多 20 个模板；后续设置应单独验证模板数量和实际下游选择行为，不能声称 from_dict 已强制数量上限。

### 4.3 MSA / 模板的空值语义

| 设置 | JSON 表达 | 意图 |
| --- | --- | --- |
| 自动搜库 | 省略 MSA 字段或 null | 留给数据管线补齐 |
| 禁用某种 MSA | `""` | 显式没有外部命中；管线可补查询序列本身 |
| 使用 MSA | 非空 A3M 文本或对应 Path | 使用用户提供结果 |
| 自动模板搜索 | templates 省略或 null | 留给数据管线 |
| 禁用模板 | `templates: []` | 不使用结构模板 |
| 自定义模板 | templates 非空数组 | 使用指定结构和映射 |

蛋白质不要只填写 paired/unpaired 的一项；当前提交层要求两项同时提供，或两项均留给搜库。已有自定义 MSA 而 templates=null 时，管线可以继续模板搜索；自定义模板配合自定义 MSA 是明确的完整输入组合。上游管线对组合有额外限制，不能认为所有 null/空值的混合都有效。关闭数据管线时必须提供推理所需的 MSA/模板状态，不能指望缺省字段自动触发搜索。

空字符串、null、字段省略必须在 UI 和持久化中区别保存，不能用 `value or None` 合并。

## 5. rna / dna：核酸

| JSON 路径（相对链对象） | RNA | DNA | 推荐类型 / 缺省 | 含义 |
| --- | --- | --- | --- | --- |
| `id` | 支持 | 支持 | 必填 string / string[] | 链 ID / 同内容多拷贝 |
| `sequence` | 支持 | 支持 | 必填 string | RNA 建议 ACGU，DNA 建议 ACGT |
| `description` | BH 支持 | BH 支持 | 可选 string | HW 不接受；TUI 未支持 |
| `modifications` | 支持 | 支持 | object[]，默认 [] | 修饰碱基列表；TUI 已支持 |
| `modifications[].modificationType` | 支持 | 支持 | 必填 string | CCD 编码，无 CCD_ 前缀 |
| `modifications[].basePosition` | 支持 | 支持 | 必填 integer | **1 起始**，位于原序列范围内 |
| `unpairedMsa` | 支持 | 不支持 | string / null，默认 null | RNA A3M 文本；空字符串禁用搜索 |
| `unpairedMsaPath` | 支持 | 不支持 | 可选 string | RNA A3M 文件 |

RNA 没有 pairedMsa / pairedMsaPath / templates；DNA 没有 MSA 或模板字段。原生解析器的字母检查比 TUI 宽松，未知核酸会映射到相应未知残基，不意味着任意字符都有明确化学含义。

## 6. ligand：配体、离子与多组分

| 字段 | 推荐类型 | 规则 | 当前 TUI |
| --- | --- | --- | --- |
| `id` | string / string[] | 必填；列表表示完整配体的多个拷贝 | copies 已支持，原 ID 不保存 |
| `ccdCodes` | 非空 string[] | 与 smiles 二选一；一个或多个 CCD / userCCD 组分 ID | **部分支持**：只保存单个 ccd_code；导入只取 codes[0] |
| `smiles` | string | 与 ccdCodes 二选一；需能被 RDKit 解析 | 已读写；最终合法性仍需后端验证 |
| `description` | string | 可选；仅 BH | 未支持 |

`{"ligand": {"id": "B", "ccdCodes": ["MG"]}}` 是一个镁离子。多组分配体如 ccdCodes=[组分1, 组分2] 表示同一配体链的不同残基；残基编号按列表顺序从 1 开始，应通过 bondedAtomPairs 描述组分连接。它与 id 列表所表示的“完整配体拷贝”不同。

SMILES 配体无法用于 bondedAtomPairs，因为没有稳定命名的原子。需要共价连接的自定义配体应使用 userCCD 定义原子名，再用 ccdCodes 引用。

## 7. bondedAtomPairs：显式共价键

结构为二端原子数组：

```json
{
  "bondedAtomPairs": [
    [["A", 2, "SG"], ["B", 1, "C1"]]
  ]
}
```

这个片段仅说明结构；实际 A 的第 2 个残基必须存在 SG 原子，B 的第 1 个 CCD 组分必须存在 C1 原子。

| 层级 | 类型 / 规则 |
| --- | --- |
| bondedAtomPairs | 数组；每一项表示一根键 |
| 每根键 | 恰好两个端点 |
| 每个端点 | `[chainId, residueId, atomName]` |
| chainId | 已定义链的字符串 ID；同聚体展开后具体某条链 |
| residueId | **1 起始**整数；蛋白质/核酸为序列位置，CCD 配体为组分列表位置 |
| atomName | 对应 CCD 的原子名字符串；不能用原子序号代替 |

BH 会检查残基编号不超过链长，并拒绝完全相同的重复键；HW 此处只检查正残基编号等基本条件。因此 TUI 应统一校验链存在、位置范围、原子名存在、无自连接和无重复无向键，不能依赖两版解析器行为相同。格式本身没有 bondOrder 子字段；这是显式共价连接，化学组分内部键级来自 CCD。

## 8. userCCD / 文件引用

### 8.1 路径

适用路径字段：protein.unpairedMsaPath、protein.pairedMsaPath、protein.templates[].mmcifPath、rna.unpairedMsaPath，以及仅 BH 的顶层 userCCDPath。

两版的 _read_file 均按 JSON 文件所在目录解析相对路径，并按文件头自动识别 gzip、xz、zstd；普通文件按 UTF-8 读取。TUI 物化时建议统一解析并复制/嵌入所需数据，防止临时文件或工作目录变化导致引用失效。

不要把文件名写进 unpairedMsa / pairedMsa / mmcif / userCCD 内容字段。BH 对部分看起来是现存文件名的短内容会报错。每组内容字段和 Path 字段在界面应严格二选一，即使部分解析器按非空真值判断允许特殊组合，也不要生成含糊输入。

当前 TUI 导入模板路径会读取并嵌入普通文本；压缩模板文件的 TUI 导入兼容性未验证。后端支持压缩路径，不代表 TUI 全部导入路径也支持。

### 8.2 自定义 CCD 内容

userCCD 是多 data block 的 CIF 文本。自定义组分 ID 通过 ligand.ccdCodes 或修饰类型引用；原子名称用于 bondedAtomPairs。以下是两版解析器要求存在的 CIF 键，不是可直接追加到 JSON 顶层的字段：

| 分类 | 必需 CIF 键 |
| --- | --- |
| 组分定义 | `_chem_comp.id`、`_chem_comp.name`、`_chem_comp.type`、`_chem_comp.formula`、`_chem_comp.mon_nstd_parent_comp_id`、`_chem_comp.pdbx_synonyms`、`_chem_comp.formula_weight` |
| 原子定义 | `_chem_comp_atom.comp_id`、`_chem_comp_atom.atom_id`、`_chem_comp_atom.type_symbol`、`_chem_comp_atom.charge`、`_chem_comp_atom.pdbx_model_Cartn_x_ideal`、`_chem_comp_atom.pdbx_model_Cartn_y_ideal`、`_chem_comp_atom.pdbx_model_Cartn_z_ideal` |
| 内部化学键 | `_chem_comp_bond.atom_id_1`、`_chem_comp_bond.atom_id_2`、`_chem_comp_bond.value_order`、`_chem_comp_bond.pdbx_aromatic_flag` |

存在这些键只是解析器的基础检查，仍需合法的 CIF 表、原子、元素、键级和一致的组分名称；不要把“存在字段”视为化学有效性校验完成。

## 9. AlphaFold Server 兼容输入（单独分类）

两版 load_fold_inputs_from_path 将**顶层数组**识别为 Server 作业列表，将顶层对象按原生 alphafold3 解析。不要把“原生作业数组”当成同一种批处理格式。TUI 自己的批量导入还支持其他包装，属于 TUI 能力，不是 run_alphafold 原生格式。

| 路径 | 类型 / 缺省 | 支持行为 |
| --- | --- | --- |
| `[].name` | 必填 string | 作业名 |
| `[].modelSeeds` | integer[]，可省略/空 | 有值时转换整数；无值随机生成一个种子 |
| `[].sequences` | object[] | Server 分子列表 |
| `[].dialect` | string | 与 version 同时出现或同时省略；指定时 alphafoldserver |
| `[].version` | integer | 指定时为 1 |
| `proteinChain.sequence` | string | 蛋白质序列 |
| `proteinChain.count` | integer，默认 1 | 拷贝数；链 ID 自动分配 |
| `proteinChain.modifications[].ptmType` | string | 可带 CCD_ 前缀，读取时去除 |
| `proteinChain.modifications[].ptmPosition` | integer | 1 起始 |
| `proteinChain.useStructureTemplate` | boolean，默认 true | false 禁用模板 |
| `rnaSequence.sequence` / `dnaSequence.sequence` | string | 核酸序列 |
| `rnaSequence.count` / `dnaSequence.count` | integer，默认 1 | 拷贝数 |
| 核酸 `modifications[].modificationType` | string | 可带 CCD_ 前缀 |
| 核酸 `modifications[].basePosition` | integer | 1 起始 |
| `ligand.ligand` | string | CCD 编码，如 CCD_ATP；读取时去 CCD_ |
| `ligand.count` | integer，默认 1 | 配体拷贝数 |
| `ion.ion` | string | 离子 CCD 编码，如 MG |
| `ion.count` | integer，默认 1 | 离子拷贝数 |

Protein Server 对象的 glycans、maxTemplateDate 虽在允许键名集合中，实际解析会**直接拒绝**；maxTemplateDate 应配置为命令行 max_template_date。Server 原生兼容入口不支持自定义 MSA、模板文件、SMILES、description、userCCD 或 bondedAtomPairs。TUI 的 Server 导入器接受的某些扩展不能反推为底层入口支持。

## 10. af3-tui 设置补充的建议顺序

| 优先级 | 补充项 | 模型 / 导入导出改动 | 界面与校验 |
| --- | --- | --- | --- |
| P0 | 稳定链 ID | EntitySpec 增加明确 ID 列表；导入保留；写回不重排 | 拷贝增减、重命名、删除时同步检查键引用 |
| P0 | bondedAtomPairs | JobSpec 增加键端点结构；双向序列化 | 从链、残基、原子逐级选择；检查范围、原子存在和重复键 |
| P0 | 多组分 ccdCodes | 单字符串升级为字符串列表；防止仅保留首组分 | 组分顺序、增加/删除、原子与跨组分键联动 |
| P0 | userCCD | 作业级内嵌 CIF；可选文件来源；HW 输出必须内嵌 | 文件/文本二选一；CCD 键、组分 ID、原子引用校验 |
| P0 | 无损导入保障 | 先识别未支持字段，拒绝静默丢弃 | 导入时明确提示哪些内容无法编辑或保留 |
| P1 | description | 四种链共用描述；仅 BH 输出 | 随所选运行版本显示/检查兼容性 |
| P1 | 原生版本策略 | 按选定后端和所用字段选择版本 | BH v4 搜库产物回到 HW 时检查可转换性 |
| P1 | MSA/模板三态 | 保留自动、禁用、自定义的明确状态 | 区分 null、空串、[]；禁止不完整蛋白 MSA 组合 |
| P1 | 路径与压缩文件 | 统一 JSON 相对路径解析、内容嵌入和物化 | 本地可读性、计算节点可见性、压缩处理 |
| P2 | 强化模板校验 | 检查模板实际链与残基映射 | 链选择、索引范围、重复映射、数量限制说明 |

现有关键损失点：description、bondedAtomPairs、userCCD/userCCDPath、原链 ID 和 ccdCodes 的第 2 个及之后组分。设置补充应先打通 JobSpec/EntitySpec → JSON 导入 → 草稿保存 → 物化导出 → 再次导入的完整链路，再增加编辑控件。

## 11. 示例

### 11.1 可用于无 MSA / 无模板输入的原生骨架

```json
{
  "name": "protein_rna_ligand",
  "modelSeeds": [1],
  "sequences": [
    {
      "protein": {
        "id": ["A", "B"],
        "sequence": "ACDEFGHIK",
        "unpairedMsa": "",
        "pairedMsa": "",
        "templates": []
      }
    },
    {
      "rna": {
        "id": "C",
        "sequence": "ACGU",
        "unpairedMsa": ""
      }
    },
    {
      "ligand": {
        "id": "D",
        "ccdCodes": ["ATP"]
      }
    },
    {
      "dna": {
        "id": "E",
        "sequence": "ACGT",
        "modifications": []
      }
    }
  ],
  "dialect": "alphafold3",
  "version": 1
}
```

这个例子明确关闭外部 MSA 和模板；预测质量与完整搜库结果不同。文件/序列示例只用于展示格式，不承诺在所有运行配置上直接可完成推理。

### 11.2 自定义模板与 MSA 的文件引用（链片段）

```json
{
  "protein": {
    "id": "A",
    "sequence": "ACDEFGHIK",
    "unpairedMsaPath": "msa/A_unpaired.a3m",
    "pairedMsaPath": "msa/A_paired.a3m",
    "templates": [
      {
        "mmcifPath": "templates/A.cif",
        "queryIndices": [0, 1, 2],
        "templateIndices": [10, 11, 12]
      }
    ]
  }
}
```

使用时放入 sequences，补齐顶层字段，版本至少按当前 TUI 的策略写 2；文件必须存在，索引必须对应文件中的真实残基。

### 11.3 BH 扩展字段（作业片段）

```json
{
  "version": 4,
  "userCCDPath": "chem/custom.cif",
  "sequences": [
    {
      "ligand": {
        "id": "B",
        "ccdCodes": ["CUSTOM1"],
        "description": "自定义命名原子的配体"
      }
    }
  ]
}
```

这是待合并到完整作业的片段。HW 不接受 version=4、userCCDPath 和 description；必须按能力检查、嵌入 CCD 内容并处理描述后再考虑转换。


## 12. Compose 补充实现状态（2026-12-10）

第 2–10 节“当前 TUI / 未支持”记录的是整理字段时的基线。补充后的入口与行为如下：

| 入口 | 新增能力 |
| --- | --- |
| 更多 → 链标识与描述 | 所有实体均可保留/编辑每个拷贝的链 ID 和 BH 描述；链重命名同步更新键引用 |
| 更多 → 配体定义 | 仅配体/CCD 实体显示，编辑 CCD 多组分列表或 SMILES；二者明确互斥 |
| Compose → 化学设置 | 作业级共价键、自定义 CCD；不属于任一实体，不再放在实体菜单中；文件读取后嵌入草稿和输出 JSON |
| 更多 → 自定义 MSA | 蛋白质和 RNA 均可选择自动、文件、禁用、A3M 文本；RNA 不显示 paired 项；空文本与自动搜索保持不同语义 |
| 更多 → 蛋白质/碱基修饰 | 原有修饰选择之外，可向选定位置填写自定义 CCD ID；最后一项删除后可保存空列表 |
| 更多 → 模板搜索 | 增加 mmCIF 文本输入，文件和文本二选一；映射不允许重复 query 索引；界面限制最多 20 个模板 |

导入导出保留 description、原链 ID、多组分 ccdCodes、bondedAtomPairs、userCCD。userCCDPath 导入时嵌入内容；文件读取支持 gzip/xz，zstd 需要运行环境安装 zstandard。未知原生顶层、实体、修饰和模板字段会报错，避免静默丢失。

链重排不会重编号；删除实体会移除涉及它的键；减少拷贝前必须先删除涉及被移除链的键。自定义 CCD 校验必需 CIF 键、原子唯一性、内部键引用以及显式共价键中的自定义原子名。内置 CCD 的完整原子命名和 SMILES 化学合法性仍由 AF3/RDKit 后端校验，不声称本地已完成完整化学验证。

HW/BH 是执行脚本的变体，不是 JSON 格式版本。通用 JSON 编解码独立保留输入格式版本，并按字段需求自动提升（例如 description 使用 v4），不按 HW/BH 修改格式版本，也不从 JSON 字段推断执行脚本。脚本只在提交预览中选择，默认 HW。提交时检查解析器兼容性；当前 HW 脚本不支持 description，需要选择 BH 或清除描述。只有物化执行输入时才按目标解析器转换兼容版本；共享搜索阶段使用 v1–v2 并省略描述这一非结构元数据，JobSpec/草稿仍保留原始描述。模板的实际结构单链性、完整模板残基索引上界仍交由后端检查；本次没有修改已安装的 AF3 源码。

验证入口：`tests/test_entity_fields.py`，覆盖字段往返、草稿持久化、错误输入、保存/取消/重开、RNA MSA、链重命名、拷贝减少、删除实体、SMILES、自定义修饰与模板文本。测试不提交真实计算作业。


### 可选配置与重置约定

可选的配体定义方式、模板输入来源、自定义 CCD 来源默认显示“无”；实体类型和提交预览中的 AF3 执行脚本版本属于必选项，保留有效值。实体“清除选项”清除描述、配体/CCD/SMILES 定义、修饰、MSA 内容与路径、模板、准备查询标记及涉及当前实体的共价键，同时清掉模板截止日期覆盖。保留序列、实体类型、拷贝数、稳定链 ID，以及其他实体的配置。清空后的配体需重新提供定义才能提交。

化学设置中的“重置”清空共价键、自定义 CCD 文本与路径、未添加的键端点，并将 CCD 来源设为“无”；点击保存后生效，取消保留原配置。实体清除不移除作业级自定义 CCD。缓存窗口重新打开时同步清空旧路径、模板日期和糖基根节点选择，避免已清除字段恢复。
