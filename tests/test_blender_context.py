"""1.16: contexto propio del asistente de Blender (contexto_blender.md)."""
import nm_common


def _paths(tmp_path, monkeypatch):
    import nm_assistant
    gen, bl = tmp_path / "contexto.md", tmp_path / "contexto_blender.md"
    monkeypatch.setattr(nm_common, "CONTEXT_PATH", gen)
    monkeypatch.setattr(nm_common, "BLENDER_CONTEXT_PATH", bl)
    monkeypatch.setattr(nm_assistant, "BLENDER_CONTEXT_PATH", bl)
    return gen, bl


def test_plantillas_sin_datos_y_vacias(tmp_path, monkeypatch):
    gen, bl = _paths(tmp_path, monkeypatch)
    assert nm_common.ensure_context_file(blender=True) == bl
    assert nm_common.ensure_context_file() == gen
    assert "Cómo empiezan mis scripts" in bl.read_text()
    # la plantilla solo trae ejemplos en comentarios: no llega nada al modelo
    assert nm_common.load_user_context(bl) == "" and nm_common.load_user_context() == ""
    bl.write_text("mío")                                       # no se pisa si ya existe
    nm_common.ensure_context_file(blender=True)
    assert bl.read_text() == "mío"


def test_cada_asistente_su_contexto(tmp_path, monkeypatch, qapp):
    import nm_assistant
    gen, bl = _paths(tmp_path, monkeypatch)
    gen.write_text("## Sobre mí\nTrabajo por las mañanas")
    bl.write_text(nm_common.BLENDER_CONTEXT_TEMPLATE.replace(
        "<!-- El asistente escribirá así", "import bpy\nrig = bpy.context.object\n<!--"))
    bp = nm_assistant.blender_system_prompt(["/tmp"])
    fp = nm_assistant.system_prompt(["/tmp"])
    assert "Trabajo por las mañanas" in bp and "Trabajo por las mañanas" in fp
    assert "rig = bpy.context.object" in bp and "Contexto del usuario para Blender" in bp
    assert "rig = bpy.context.object" not in fp and "para Blender" not in fp
    assert "síguelo al pie de la letra" in bp


def test_boton_de_cada_pestana(tmp_path, monkeypatch, qapp):
    import nm_assistant
    gen, bl = _paths(tmp_path, monkeypatch)
    monkeypatch.setattr(nm_assistant, "ensure_context_file",
                        lambda blender=False: nm_common.ensure_context_file(blender))
    opened = []
    monkeypatch.setattr(nm_assistant.QDesktopServices, "openUrl",
                        lambda url: opened.append(url.toLocalFile()) or True)

    class Fake:
        def _chat(self, *a):
            pass
    nm_assistant.AssistantTab._edit_context(Fake(), blender=True)
    nm_assistant.AssistantTab._edit_context(Fake())
    assert opened == [str(bl), str(gen)]
