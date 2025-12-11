import sqlite3
import json
from langchain_community.chat_models import ChatOllama
from langchain_core.prompts import ChatPromptTemplate
from tqdm import tqdm

def enriquecer_base_datos():
    print("... Extrayendo ...")
    llm = ChatOllama(model="mistral", temperature=0, format="json")
    prompt = ChatPromptTemplate.from_template('Extrae marca, modelo, capacidad, color de: "{titulo}". JSON keys: marca, modelo, capacidad, color.')
    chain = prompt | llm

    conn = sqlite3.connect("ecommerce_colombia.db")
    cursor = conn.cursor()

    try: cursor.execute("SELECT id, titulo FROM productos WHERE marca IS NULL")
    except: return "Error: Tabla no existe."

    filas = cursor.fetchall()
    if not filas: return "SQL_READY" # Si ya estaba listo, fuerza el siguiente paso

    print(f"🧠 [OLLAMA] Procesando {len(filas)} productos...")

    for pid, titulo in tqdm(filas, desc="Procesando"):
        try:
            res = chain.invoke({"titulo": titulo})
            data = json.loads(res.content)
            cursor.execute('UPDATE productos SET marca=?, modelo=?, capacidad=?, color=? WHERE id=?',
                          (data.get("marca",""), data.get("modelo",""), data.get("capacidad",""), data.get("color",""), pid))
        except: continue

    conn.commit(); conn.close()
    # NUEVA SEÑAL SIMPLE
    return "SQL_READY"
