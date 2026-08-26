from fastapi import Request
from fastapi.templating import Jinja2Templates

from app.config import LOCAL_AGENT_URL, RUNTIME_MODE

templates = Jinja2Templates(directory="app/templates")
templates.env.globals["runtime_mode"] = RUNTIME_MODE
templates.env.globals["is_cloud"] = RUNTIME_MODE == "cloud"
templates.env.globals["local_agent_url"] = LOCAL_AGENT_URL


def render_template(request: Request, name: str, context: dict | None = None):
    ctx = dict(context or {})
    ctx["request"] = request
    if RUNTIME_MODE == "cloud":
        ctx.setdefault("cloud_user_id", request.session.get("user_id"))
    return templates.TemplateResponse(name, ctx)
