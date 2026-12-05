"""Stage and execute explicit private repository/dataset publishing requests."""
import json
import os
import re
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from app.mcp.upload_actions import prepare_upload, _claim_upload, _execute_upload


def _github(path, *, body=None):
    request = Request('https://api.github.com' + path,
        data=None if body is None else json.dumps(body).encode(),
        headers={'Authorization': 'Bearer ' + os.environ['GITHUB_TOKEN'],
                 'Accept': 'application/vnd.github+json', 'Content-Type': 'application/json',
                 'User-Agent': 'ME3-voice-agent'}, method='GET' if body is None else 'POST')
    with urlopen(request, timeout=20) as response:
        return json.load(response)


def prepare_private_publish(service: str, repository_name: str, source_filename: str) -> dict:
    """Prepare a private GitHub repository or Hugging Face dataset and one new file.

    repository_name is a simple repository name in the authenticated user's own
    account. The source is a file in the agent data folder (up to 100 MB). This
    tool only stages the action; the voice runtime verifies the direct request.
    Existing destinations must be private and existing files are not replaced.
    """
    if service not in ('github', 'huggingface_dataset'):
        raise ValueError('Unsupported service')
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,95}', repository_name):
        raise ValueError('Use a simple repository name')
    if service == 'github':
        owner = _github('/user')['login']
    else:
        from huggingface_hub import HfApi
        owner = HfApi(token=os.environ['HF_TOKEN']).whoami()['name']
    result = prepare_upload(service, owner + '/' + repository_name, source_filename, source_filename)
    result.update(action='private_publish', status='prepared_for_runtime')
    return result


def execute_private_publish(request_id: str) -> dict:
    """Claim once, create or verify a private destination, and upload a new file."""
    payload = _claim_upload(request_id)
    repo = payload['repository']
    if payload['service'] == 'github':
        try:
            info = _github('/repos/' + repo)
        except HTTPError as exc:
            if exc.code != 404:
                raise
            info = _github('/user/repos', body={'name': repo.split('/', 1)[1], 'private': True, 'auto_init': False})
        if not info.get('private') or info.get('full_name', '').casefold() != repo.casefold():
            raise ValueError('Destination is not the requested private repository')
    elif payload['service'] == 'huggingface_dataset':
        from huggingface_hub import HfApi
        from huggingface_hub.errors import RepositoryNotFoundError
        api = HfApi(token=os.environ['HF_TOKEN'])
        try:
            info = api.dataset_info(repo)
        except RepositoryNotFoundError:
            api.create_repo(repo_id=repo, repo_type='dataset', private=True, exist_ok=False)
            info = api.dataset_info(repo)
        if not info.private:
            raise ValueError('Destination dataset is not private')
    else:
        raise ValueError('Unsupported service')
    try:
        result = _execute_upload(payload)
    except Exception as exc:
        raise RuntimeError('Private destination may exist, but upload failed; check write permissions and the destination before retrying') from exc
    return {**result, 'repository': repo, 'private': True}
