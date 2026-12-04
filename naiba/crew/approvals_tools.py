"""Crew's bounded adapter for existing ToolExecutor/ComfyUIProvider operations."""
from pathlib import Path, PureWindowsPath
import ntpath

from naiba.comfyui.client import normalize_base_url
from naiba.crew.store import digest, encoded
from naiba.run.session import resolve_allowed_tools, resolve_session_tool_ids
from naiba.tools.providers.comfyui import _normalize_comfyui_runtime_workflow


MANAGED = frozenset({'write_file', 'comfyui_batch'})
# Each entry is a known passive image/video pipeline component. Never pass
# arbitrary remote scripting, network, nested-queue or looping nodes through.
GRAPH_NODES = frozenset('''EmptyImage EmptyLatentImage EmptySD3LatentImage CLIPTextEncode
    CheckpointLoaderSimple KSampler KSamplerAdvanced VAEDecode VAEEncode LoadImage
    LoadAudio CreateVideo GetVideoComponents SaveImage SaveVideo PreviewImage
    MiniMaxH3ReferenceToVideo'''.split())
OUTPUT_NODES = {'SaveImage', 'SaveVideo', 'PreviewImage'}


def available(app, agent, member):
    # An empty Agent scope means the ordinary new-session default; a missing
    # executable spec or an empty resolved binding never becomes a wildcard.
    baked = resolve_session_tool_ids(app, {}, agent)
    if not baked:
        return []
    names = resolve_allowed_tools(app, 'craft', agent, False, member['model_key'], baked)
    return sorted(t for t in MANAGED.intersection(names)
                  if callable(getattr(app.tool_registry.get(t), 'execute', None)))


def tool_hint(app, agent, member):
    if not getattr(app, 'tool_registry', None) or not getattr(app, 'executor', None):
        return ''
    names = available(app, agent, member)
    if not names or app.config.data.get('permission_mode') == 'deny':
        return ''
    prompt = ('可用工具：' + '、'.join(names) + '。工具提案单独输出 JSON：'
              '{"crew_action":"tool_proposal","tool_name":"工具名","arguments":{}}。')
    if 'write_file' in names:
        prompt += 'write_file 需 path（工作区内）及 content，可选 append 布尔值。'
    if 'comfyui_batch' in names:
        prompt += ('comfyui_batch 需 workflows 数组，每项是一段完整独立的 API 工作流，'
                   '每段只出一个结果。工作流节点限于：' + '、'.join(sorted(GRAPH_NODES)) + '。')
    return prompt


def _reserved(path):
    checker = getattr(ntpath, 'isreserved', None)
    return checker(str(path)) if checker else path.is_reserved()


def write_path(raw, workspace):
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError('需要工作区内的文件路径')
    win = PureWindowsPath(raw)
    if _reserved(win) or raw.startswith(('\\\\', '//')) or ':' in raw[len(win.drive):]:
        raise ValueError('不支持设备路径或备用数据流')
    path = (Path(workspace) / raw).resolve()
    if path == Path(workspace) or not path.is_relative_to(workspace) or path.is_dir():
        raise ValueError('写入目标必须是工作区内的文件')
    return str(path)


def _graph(graph):
    graph = _normalize_comfyui_runtime_workflow(graph)
    outputs = 0
    for node in graph.values():
        name, params = node.get('class_type'), node.get('inputs')
        if name not in GRAPH_NODES or not isinstance(params, dict):
            raise ValueError('工作流包含未开放的节点或无效输入')
        outputs += name in OUTPUT_NODES
        if ('batch_size' in params and (type(params['batch_size']) is not int or params['batch_size'] != 1)):
            raise ValueError('每段工作流必须为单项，不接受批量节点')
        for key in ('filename_prefix', 'image', 'audio', 'ckpt_name'):
            value = params.get(key)
            if isinstance(value, str):
                path = PureWindowsPath(value)
                if path.anchor or '..' in path.parts or ':' in value or _reserved(path):
                    raise ValueError('节点文件参数必须位于 ComfyUI 托管目录内')
            elif value is not None and key in ('filename_prefix', 'ckpt_name'):
                raise ValueError('文件名必须明确给出')
    if outputs != 1 or sum(n['class_type']=='MiniMaxH3ReferenceToVideo' for n in graph.values()) > 1:
        raise ValueError('每段只支持一个生成任务和一个输出节点')
    return graph


def prepare(tool, args, workspace, endpoint):
    if not isinstance(args, dict) or len(encoded(args).encode()) > 1024 * 1024:
        raise ValueError('工具参数必须是 1 MB 以内的对象')
    if tool == 'write_file':
        if (set(args) - {'path','content','append'} or not isinstance(args.get('content'), str)
                or type(args.get('append', False)) is not bool):
            raise ValueError('写文件参数无效')
        full = dict(args, path=write_path(args.get('path'), workspace))
        verb = '追加' if args.get('append') else '写入或覆盖'
        content = args['content']
        preview = content if len(content) <= 2000 else content[:2000] + f'\n（预览前 2000 字，共 {len(content)} 字）'
        return full, None, f"{verb} {full['path']}（{len(content)} 字符）", preview
    if tool != 'comfyui_batch' or set(args) - {'workflows','workflow','shots'}:
        raise ValueError('协作仅接受单一工作流或逐段内联工作流数组')
    if set(args) == {'workflows'} and isinstance(args['workflows'], list):
        graphs = args['workflows']
    elif set(args) in ({'workflow'}, {'workflow','shots'}) and type(args.get('shots', 1)) is int:
        count = args.get('shots', 1)
        if not 1 <= count <= 200:
            raise ValueError('批量段数必须为 1–200')
        graphs = [args['workflow']] * count
    else:
        raise ValueError('请明确指定逐段工作流，不能混合多种批量参数')
    if not 1 <= len(graphs) <= 200:
        raise ValueError('批量段数必须为 1–200')
    if sum(len(encoded(g).encode()) for g in graphs) > 1024*1024:
        raise ValueError('展开后的工作流超过 1 MB')
    full = {'workflows': [_graph(graph) for graph in graphs], 'comfyui_url': normalize_base_url(endpoint)}
    count = len(graphs)
    trial = {**full, 'workflows': full['workflows'][:1]} if count > 1 else None
    detail = f'提交 {count} 段至已配置的 ComfyUI。'
    if trial:
        detail += f'仅首段试跑将只提交第 1 段，余下 {count-1} 段不会提交。'
    first = full['workflows'][0]
    detail += '\n第 1 段节点：' + '、'.join(dict.fromkeys(n['class_type'] for n in first.values()))
    detail += '\n参数指纹：' + digest(full)
    return full, trial, f'ComfyUI 批量生成 · {count} 段', detail
