from sentence_transformers import SentenceTransformer, InputExample, losses
from torch.utils.data import DataLoader
import json

MODEL_BASE = "paraphrase-multilingual-mpnet-base-v2"
OUTPUT_MODEL = "product-matcher-mpnet"

# 1️⃣ Modelo base
model = SentenceTransformer(MODEL_BASE)

# 2️⃣ Dataset
train_examples = []

def norm(t):
    return t.lower().strip()

with open("dataset.jsonl", "r", encoding="utf-8-sig") as f:
    for i, line in enumerate(f, 1):
        line = line.strip()
        if not line:
            continue
        try:
            d = json.loads(line)
        except json.JSONDecodeError:
            print(f"Línea {i} inválida, saltada")
            continue

        if not all(k in d for k in ("text1", "text2", "label")):
            print(f"Línea {i} incompleta, saltada")
            continue

        train_examples.append(
            InputExample(
                texts=[norm(d["text1"]), norm(d["text2"])],
                label=float(d["label"])
            )
        )

print(f"Pares de entrenamiento cargados: {len(train_examples)}")

# 3️⃣ DataLoader
train_dataloader = DataLoader(
    train_examples,
    shuffle=True,
    batch_size=16
)

# 4️⃣ Loss contrastiva
train_loss = losses.CosineSimilarityLoss(model)

# 5️⃣ Entrenamiento
model.fit(
    train_objectives=[(train_dataloader, train_loss)],
    epochs=3,          # ⬅️ mejor que 2
    warmup_steps=100,
    show_progress_bar=True
)

# 6️⃣ Guardar modelo
model.save(OUTPUT_MODEL)
print(f"Modelo guardado en: {OUTPUT_MODEL}")