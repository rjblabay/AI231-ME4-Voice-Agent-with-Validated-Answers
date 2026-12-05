"""Remote dataset writes with commit-pinned byte-for-byte readback."""
import base64,hashlib
from pathlib import Path
from app import remote_repositories as remote


def _checked(files,read):
    proofs=[]
    for file in files:
        actual=hashlib.sha256(read(file['path'])).hexdigest()
        if actual!=file['sha256']:raise ValueError('Uploaded file readback did not match the exported CSV/card.')
        proofs.append({'path':file['path'],'sha256':actual,'rows':file.get('rows')})
    return proofs


def upload_files(service,repository,private,files):
    if service=='huggingface':
        from huggingface_hub import CommitOperationAdd,hf_hub_download
        from huggingface_hub.errors import RepositoryNotFoundError
        api=remote.hf();args={'repo_id':repository,'repo_type':'dataset'}
        try:info=api.repo_info(**args)
        except RepositoryNotFoundError:
            api.create_repo(**args,private=private);info=api.repo_info(**args)
        if info.private!=private:raise ValueError('Existing dataset visibility differs from the requested visibility.')
        def read(path,revision):
            return Path(hf_hub_download(**args,filename=path,revision=revision,token=api.token)).read_bytes()
        existing=api.list_repo_files(**args) if info.sha else []
        collisions=[f for f in files if f['path'] in existing]
        for file in collisions:
            if hashlib.sha256(read(file['path'],info.sha)).hexdigest()!=file['sha256']:
                raise ValueError('The destination already contains different files. Choose a new dataset name or request an explicit update.')
        pending=[f for f in files if f['path'] not in existing]
        revision=info.sha
        if pending:
            commit=api.create_commit(**args,operations=[CommitOperationAdd(path_in_repo=f['path'],path_or_fileobj=f['content'].encode()) for f in pending],
                commit_message='ME4: publish verified calculation dataset',parent_commit=info.sha)
            revision=commit.oid
        verified=api.repo_info(**args)
        if verified.sha!=revision or verified.private!=private:raise ValueError('Dataset commit or visibility verification failed.')
        proofs=_checked(files,lambda path:read(path,revision))
        return {'verified':True,'status':'verified','url':'https://huggingface.co/datasets/'+repository,
                'revision':revision,'repository':repository,'repo_type':'dataset','private':private,'files':proofs}
    if service!='github':raise ValueError('Unsupported dataset publication service.')
    base='/repos/'+repository;created=False
    try:info=remote.github(base)
    except remote.RemoteError as exc:
        if exc.code!=404:raise
        owner,name=repository.split('/')
        identity=remote.github('/user')['login']
        endpoint='/user/repos' if owner.casefold()==identity.casefold() else '/orgs/'+owner+'/repos'
        remote.github(endpoint,'POST',{'name':name,'private':private,'auto_init':True});info=remote.github(base);created=True
    if info['private']!=private:raise ValueError('Existing repository visibility differs from the request.')
    # Contents API writes are reconciled by the existing versioned publisher.
    revisions=[]
    for file in files:
        payload={'path':file['path'],'content_base64':base64.b64encode(file['content'].encode()).decode(),'private':private}
        operation='publish'
        if created and file['path']=='README.md':
            initial=remote.github(base+'/contents/README.md')
            payload['expected_revision']=initial['sha'];operation='write_file'
        result=remote.github_change(operation,repository,payload);revisions.append(result['revision'])
    branch=info['default_branch'];head=remote.github(base+'/git/ref/heads/'+branch)['object']['sha']
    from urllib.parse import urlencode
    def read(path):
        response=remote.github(base+'/contents/'+remote.remote_path(path)+'?'+urlencode({'ref':head}))
        if response.get('encoding')!='base64':raise ValueError('Remote file could not be read back.')
        return base64.b64decode(response['content'])
    proofs=_checked(files,read)
    return {'verified':True,'status':'verified','url':'https://github.com/'+repository,'revision':head,
            'repository':repository,'private':private,'files':proofs}
