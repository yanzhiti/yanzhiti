import logging
import json
import requests
from datetime import datetime

logger = logging.getLogger(__name__)

class StructuredErrorContext:
    def __init__(self, tool, params, caller):
        self.tool = tool
        self.params = params
        self.caller = caller
        self.timestamp = datetime.utcnow().isoformat()

    def log(self, exc):
        context = {
            'tool': self.tool,
            'params': self.params,
            'caller': self.caller,
            'timestamp': self.timestamp,
            'exception_type': type(exc).__name__,
            'exception_message': str(exc)
        }
        logger.error(json.dumps(context))


def call_tool(tool, params):
    context = StructuredErrorContext(tool, params, 'call_tool')
    try:
        # Simulated tool call
        if tool == 'example_tool':
            return {'result': 'success'}
        else:
            raise ValueError('Unknown tool')
    except requests.ConnectionError as exc:
        context.log(exc)
        raise RuntimeError(f'调用 {tool} 失败: {exc}') from exc
    except json.JSONDecodeError as exc:
        context.log(exc)
        raise RuntimeError(f'调用 {tool} 失败: {exc}') from exc
    except ValueError as exc:
        context.log(exc)
        raise RuntimeError(f'调用 {tool} 失败: {exc}') from exc
    except Exception as exc:
        context.log(exc)
        raise RuntimeError(f'调用 {tool} 失败: {exc}') from exc


class Orchestrator:
    def __init__(self):
        self.tools = {}

    def execute(self, tool, params):
        context = StructuredErrorContext(tool, params, 'Orchestrator.execute')
        try:
            result = call_tool(tool, params)
            return result
        except requests.ConnectionError as exc:
            context.log(exc)
            raise RuntimeError(f'调用 {tool} 失败: {exc}') from exc
        except json.JSONDecodeError as exc:
            context.log(exc)
            raise RuntimeError(f'调用 {tool} 失败: {exc}') from exc
        except ValueError as exc:
            context.log(exc)
            raise RuntimeError(f'调用 {tool} 失败: {exc}') from exc
        except Exception as exc:
            context.log(exc)
            raise RuntimeError(f'调用 {tool} 失败: {exc}') from exc

    def batch_execute(self, tasks):
        results = []
        for task in tasks:
            tool = task.get('tool')
            params = task.get('params', {})
            context = StructuredErrorContext(tool, params, 'Orchestrator.batch_execute')
            try:
                result = self.execute(tool, params)
                results.append(result)
            except requests.ConnectionError as exc:
                context.log(exc)
                raise RuntimeError(f'调用 {tool} 失败: {exc}') from exc
            except json.JSONDecodeError as exc:
                context.log(exc)
                raise RuntimeError(f'调用 {tool} 失败: {exc}') from exc
            except ValueError as exc:
                context.log(exc)
                raise RuntimeError(f'调用 {tool} 失败: {exc}') from exc
            except Exception as exc:
                context.log(exc)
                raise RuntimeError(f'调用 {tool} 失败: {exc}') from exc
        return results

    def feedback(self, error_info):
        logger.error(f'Feedback received: {error_info}')
        return {'status': 'error_logged'}
