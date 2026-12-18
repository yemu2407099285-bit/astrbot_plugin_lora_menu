# 角色卡：<角色名>

- **角色标识**：`<英文ID或常用称呼>`
- **参考立绘**：`<如有本地路径可填，没有留空>`
- **年龄与骨相档位**：`<如：20s adult woman, slender build / teenage girl 15, petite ...>`
- **专属 LoRA（可选）**：`<无 / LoRA文件名 + 推荐权重 + 触发词>`

---

## 1. 核心外貌锚点（Canonical Identity Block，跨图一字不改）

> 用途：直接贴入任何场景的 `character` 描述中，保证跨图五官、发型、发色、体型一致。

```text
original character, <age and body build>, <face shape and skin tone>, <eye colour and iris detail>, <exact hair colour including dual-tone tips or inner colour if any>, <exact hairstyle, bangs, braids, ahoge, hair accessories with left/right side>, <any permanent mark such as mole under left eye>
```

---

## 2. 服装变体（Outfit Variants）

### Default（立绘默认常服）
```text
<exact default outfit from top to bottom, main colours, fabric behaviour, footwear>
```

### Casual（日常便服）
```text
<casual outfit description>
```

### Cover / Alt（封面 / 特殊造型）
```text
<special outfit or semi-undressed state if needed for cover mode>
```

---

## 3. 防走形纪律与禁止项

- **不可改变的硬特征**：`<例如：右侧蓝色交叉发夹、左眼角泪痣、琥珀色瞳孔>`
- **防先验污染**：`<例如：无光环、无兽耳（正文中不要提这些词）>`
- **易错提醒**：`<例如：双色发必须写 black hair with silver inner layer，防染成全银发>`
