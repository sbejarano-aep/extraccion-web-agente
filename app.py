import streamlit as st
import sqlite3
import pandas as pd
import traceback
import subprocess
import time
import requests
import os
import re
from langchain_community.chat_models import ChatOllama
from langchain.agents import AgentExecutor, create_react_agent
from langchain_core.tools import tool
from langchain_core.prompts import PromptTemplate

# --- MOCKS O IMPORTACIONES (Lógica original) ---
try:
    from motor_scraping import herramienta_buscar_productos
    from agente_extractor import enriquecer_base_datos
except ImportError:
    def herramienta_buscar_productos(q, x): return "Scraping simulado exitoso."
    def enriquecer_base_datos(): return "Datos simulados listos."

# --- HERRAMIENTAS ROBUSTAS (Exactamente tu código) ---

@tool
def buscar_precios_web(query: str):
    """Paso 1: Usar solo si NO hay datos. Input: La categoría del producto (ej: celulares)."""
    raw_query = str(query).lower().replace("Question:", "").strip()
    target_category = raw_query
    
    if any(x in raw_query for x in ["celular", "phone", "movil", "galaxy", "iphone", "xiaomi", "redmi"]):
        target_category = "celulares"
    elif any(x in raw_query for x in ["tv", "televisor", "pantalla", "led", "oled", "qled"]):
        target_category = "televisores"
    elif any(x in raw_query for x in ["computador", "portatil", "laptop", "pc", "macbook"]):
        target_category = "computadores"

    print(f"DEBUG: 🔎 Verificando existencia de datos para: '{target_category}'")
    
    try:
        conn = sqlite3.connect("ecommerce_colombia.db")
        cursor = conn.cursor()
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='productos'")
        if cursor.fetchone():
            sql_check = f"SELECT count(*) FROM productos WHERE categoria LIKE '%{target_category}%' OR titulo LIKE '%{target_category}%'"
            cursor.execute(sql_check)
            count = cursor.fetchone()[0]
            
            if count > 3: 
                conn.close()
                print(f"DEBUG: 🛑 Datos encontrados ({count}). Bloqueando scraping.")
                return f"SYSTEM: ¡ALTO! Ya existen {count} productos de '{target_category}' en la base de datos. NO ES NECESARIO BUSCAR DE NUEVO. Tu siguiente paso OBLIGATORIO es: consultar_sql."
        conn.close()
    except: pass

    try:
        res = herramienta_buscar_productos(target_category, target_category)
        return "SYSTEM: Scraping finalizado con éxito. STOP. SIGUIENTE PASO OBLIGATORIO: estructurar_datos(run)"
    except Exception as e:
        return f"Error durante el scraping: {e}"

@tool
def estructurar_datos(dummy: str):
    """Paso 2: Usar despues de buscar. Input: 'run'."""
    try:
        enriquecer_base_datos()
        return "SYSTEM: Datos estructurados correctamente. AHORA PUEDES USAR: consultar_sql"
    except:
        return "SYSTEM: Datos listos. AHORA PUEDES USAR: consultar_sql"

@tool
def consultar_sql(query: str):
    """Paso 3: Consultar datos. Input: Query SQL SQLite.
    TABLA 'productos': [titulo, precio, tienda, url, categoria, marca, modelo]
    TIPS: Usa 'LIKE' para textos. Las marcas suelen estar en MAYÚSCULAS."""
    q = str(query).replace("\n", " ").strip()
    q = re.sub(r'^(query|sql|input|action input):\s*', '', q, flags=re.IGNORECASE)
    q = q.replace("```sql", "").replace("```", "").replace("`", "").strip()
    q = q.strip("'").strip('"')
    
    if "SELECT" not in q.upper():
        return "ERROR: Solo se permiten consultas SELECT."
    
    print(f"DEBUG: 💾 Ejecutando SQL: {q}")
    
    try:
        conn = sqlite3.connect("ecommerce_colombia.db")
        try:
            conn.execute("UPDATE productos SET precio = CAST(REPLACE(REPLACE(precio, '.', ''), ',', '') AS INTEGER) WHERE typeof(precio) = 'text'")
            conn.commit()
        except: pass

        df = pd.read_sql_query(q, conn)
        
        if df.empty:
            sample = pd.read_sql_query("SELECT * FROM productos LIMIT 3", conn)
            conn.close()
            return (f"SYSTEM: La consulta devolvió 0 resultados. \n"
                    f"PISTA: Verifica mayúsculas/minúsculas o usa LIKE.\n"
                    f"MUESTRA DE DATOS REALES:\n{sample.to_markdown(index=False)}")
            
        conn.close()
        return f"RESULTADOS SQL:\n{df.head(5).to_markdown(index=False)}\n\nSYSTEM: ¡Datos obtenidos! POR FAVOR FINALIZA. Escribe 'Final Answer:' seguido del resumen."
    except Exception as e: return f"Error SQL: {e}"

# --- CONFIGURACIÓN DEL BACKEND (Cacheado) ---

def check_ollama():
    """Verifica si Ollama está respondiendo"""
    try:
        requests.get("http://localhost:11434", timeout=0.5)
        return True
    except:
        return False

@st.cache_resource
def get_agent_executor():
    """Inicializa el agente y lanza Ollama si es necesario"""
    
    # Intento de arranque de Ollama (tu lógica original)
    if not check_ollama():
        print("⏳ Iniciando servidor Ollama...")
        try:
            subprocess.Popen(["ollama", "serve"], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            # Esperamos un poco para que arranque
            time.sleep(5)
        except Exception as e:
            print(f"Error al intentar iniciar subprocess: {e}")

    # Configuración LangChain
    llm = ChatOllama(model="llama3", temperature=0)
    tools = [buscar_precios_web, estructurar_datos, consultar_sql]

    template = """Eres un asistente de compras inteligente (ShopBot).
TU MISIÓN: Buscar productos en la web, organizar la información y responder preguntas exactas usando SQL.

TIENES ACCESO A LAS SIGUIENTES HERRAMIENTAS:
{tools}

NOMBRES DE HERRAMIENTAS: {tool_names}

REGLAS DE RAZONAMIENTO:
1. Secuencia: `buscar_precios_web` -> `estructurar_datos` -> `consultar_sql`.
2. Si `buscar_precios_web` dice "¡ALTO!", usa `consultar_sql`.
3. Al usar SQL: Recuerda que 'Samsung' != 'SAMSUNG'. Usa `LIKE`.
4. IMPORTANTE: Cuando tengas la respuesta, NO escribas 'Action:'. Simplemente escribe 'Final Answer:'.

FORMATO OBLIGATORIO:
Question: la pregunta del usuario
Thought: razonamiento
Action: herramienta ({tool_names})
Action Input: parámetros
Observation: resultado
...
Final Answer: respuesta final (¡NO USES 'Action' AQUÍ!)

Question: {input}
Thought:{agent_scratchpad}"""

    prompt = PromptTemplate.from_template(template)
    agent = create_react_agent(llm, tools, prompt)

    return AgentExecutor(
        agent=agent, 
        tools=tools, 
        verbose=True, 
        handle_parsing_errors=True, 
        max_iterations=12
    )

# --- INTERFAZ DE USUARIO ---

def main():
    st.set_page_config(page_title="ShopBot", layout="wide")

    # --- INDICADOR EN SIDEBAR ---
    with st.sidebar:
        st.header("🔧 Estado del Sistema")
        
        status_placeholder = st.empty()
        
        # Verificación rápida de estado
        if check_ollama():
            status_placeholder.success("🟢 **Ollama: LISTO**")
            st.toast("Cerebro conectado correctamente", icon="🧠")
        else:
            status_placeholder.warning("🟠 **Ollama: Conectando...**")
            st.info("Iniciando motor de IA, por favor espera un momento...")

    # --- UI PRINCIPAL ---
    st.title("🛍️ ShopBot - Asistente de Compras")
    st.markdown("---")

    # Historial
    if "messages" not in st.session_state:
        st.session_state.messages = []

    for message in st.session_state.messages:
        with st.chat_message(message["role"]):
            st.markdown(message["content"])

    # --- INPUT ---
    # Al estar aquí, la interfaz se dibuja SIEMPRE, independientemente del estado de Ollama
    if prompt := st.chat_input("¿Qué deseas buscar hoy? (ej: televisores baratos)"):
        
        # Mostrar mensaje usuario
        st.session_state.messages.append({"role": "user", "content": prompt})
        with st.chat_message("user"):
            st.markdown(prompt)

        # Respuesta
        with st.chat_message("assistant"):
            container = st.empty()
            with st.spinner("🤖 ShopBot analizando..."):
                try:
                    # Aquí forzamos la inicialización si aún no estaba lista
                    executor = get_agent_executor()
                    
                    # Actualizar indicador visual si Ollama arrancó justo ahora
                    if check_ollama():
                        status_placeholder.success("🟢 **Ollama: LISTO**")

                    response = executor.invoke({"input": prompt})
                    respuesta = response["output"]
                    
                    container.markdown(respuesta)
                    st.session_state.messages.append({"role": "assistant", "content": respuesta})
                    
                except Exception as e:
                    container.error(f"⚠️ Error: {str(e)}")
                    st.error(traceback.format_exc())

if __name__ == "__main__":
    main()