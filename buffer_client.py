"""Buffer GraphQL and tus integration (local files, TikTok drafts/schedules).

Official API docs verified 2026-12-21:
https://developers.buffer.com/guides/hosting-media.html
https://developers.buffer.com/guides/posts-and-scheduling.html
https://developers.buffer.com/types/CreatePostInput.html

This module never sends shareNow/shareNext. Creation is NOT idempotent at
Buffer: a caller must persist its own operation ID/state before create_post,
and MUST NOT retry BufferAmbiguousError without reconciling the remote post.
"""
from __future__ import annotations

import base64
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urljoin, urlsplit

import requests


API_URL = 'https://api.buffer.com'
UPLOAD_URL = 'https://uploads.buffer.com/uploads'
MAX_VIDEO_BYTES = 1024 * 1024 * 1024
SINGLE_UPLOAD_LIMIT = 100 * 1024 * 1024
CHUNK_SIZE = 48 * 1024 * 1024
VIDEO_EXTENSIONS = {'.mp4', '.mov', '.m4v', '.avi', '.webm'}
POST_STATES = {'draft', 'needs_approval', 'scheduled', 'sending', 'sent', 'error'}
_CHANNEL_FIELDS = 'id name displayName service organizationId type isDisconnected isLocked isQueuePaused timezone allowedActions externalLink'
_POST_FIELDS = 'id status dueAt sentAt channelId text schedulingType error { message }'


class BufferError(Exception):
    """Definite error; message contains no raw HTTP body or authorization data."""
    ambiguous = False

    def __init__(self, message: str, *, status_code: Optional[int] = None, retry_after: Optional[int] = None):
        super().__init__(message)
        self.status_code = status_code
        self.retry_after = retry_after
        self.remote_id: Optional[str] = None


class BufferAmbiguousError(BufferError):
    """A write may have succeeded. Stop and reconcile; DO NOT retry blindly."""
    ambiguous = True

    def __init__(self, message: str, *, remote_id: Optional[str] = None, status_code: Optional[int] = None):
        super().__init__(message, status_code=status_code)
        self.remote_id = remote_id


def _require_string(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise BufferError(f'{label} obrigatório.')
    return value.strip()


def _metadata(filename: str, organization_id: str) -> str:
    encode = lambda value: base64.b64encode(value.encode('utf-8')).decode('ascii')
    return f'filename {encode(filename)},organizationId {encode(organization_id)}'


def _safe_upload_location(location: Any) -> str:
    """Only send tokens to Buffer's exact upload origin; reject redirects."""
    if not isinstance(location, str) or not location.strip():
        raise BufferAmbiguousError('Buffer não forneceu a URL de retomada do upload.')
    try:
        url = urljoin(UPLOAD_URL, location)
        parts = urlsplit(url)
        if (parts.scheme != 'https' or parts.hostname != 'uploads.buffer.com'
                or parts.port not in (None, 443) or parts.username or parts.password
                or parts.fragment or not parts.path.startswith('/uploads/')):
            raise ValueError
    except (ValueError, TypeError):
        raise BufferAmbiguousError('Buffer retornou URL de upload inesperada; não seguiremos o endereço.') from None
    return url


def _utc_schedule(value: Any) -> str:
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except ValueError:
            raise BufferError('Data de agendamento inválida. Use ISO 8601 com fuso horário.') from None
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise BufferError('Data de agendamento deve incluir data, hora e fuso horário.')
    value = value.astimezone(timezone.utc)
    if value <= datetime.now(timezone.utc):
        raise BufferError('A data de agendamento precisa estar no futuro.')
    return value.isoformat(timespec='milliseconds').replace('+00:00', 'Z')


class BufferClient:
    def __init__(self, api_key: str, session: Optional[requests.Session] = None):
        self._api_key = _require_string(api_key, 'Chave de API do Buffer')
        if '\n' in self._api_key or '\r' in self._api_key:
            raise BufferError('Chave de API do Buffer inválida.')
        self._session = session if session is not None else requests.Session()

    def _headers(self) -> dict[str, str]:
        return {'Authorization': f'Bearer {self._api_key}', 'Accept': 'application/json'}

    def _sanitize(self, message: Any) -> str:
        if not isinstance(message, str):
            return 'Resposta de erro do Buffer.'
        # Never include our own secret in app-facing/diagnostic errors.
        return ' '.join(message.replace(self._api_key, '[redacted]').split())[:500]

    def _request(self, method: str, url: str, *, write: bool = False,
                 timeout=(10, 120), headers=None, **kwargs):
        try:
            return self._session.request(method, url, headers={**self._headers(), **(headers or {})},
                                         timeout=timeout, allow_redirects=False, **kwargs)
        except requests.RequestException:
            if write:
                raise BufferAmbiguousError('Conexão interrompida durante operação de escrita no Buffer. Confira o painel antes de tentar novamente.') from None
            raise BufferError('Não foi possível consultar o Buffer. Verifique a conexão.') from None

    @staticmethod
    def _http_error(response, *, write=False) -> None:
        status = response.status_code
        if 200 <= status < 300:
            return
        if write and (status >= 500 or status in (408, 409) or 300 <= status < 400):
            raise BufferAmbiguousError(f'Resposta HTTP {status} inconclusiva do Buffer. Não repita sem verificar o painel.', status_code=status)
        retry_after = None
        try:
            retry_after = int(response.headers.get('Retry-After', ''))
        except (ValueError, TypeError, AttributeError):
            pass
        detail = {
            400: 'Entrada inválida.', 401: 'Chave inválida ou expirada.',
            403: 'Permissão insuficiente. Confira os escopos da chave e acesso ao canal/organização.',
            404: 'Recurso não encontrado.', 413: 'Arquivo grande demais.',
            415: 'Formato de arquivo não suportado.', 422: 'Arquivo ou dados rejeitados.',
            429: 'Limite de requisições atingido. Aguarde antes de tentar novamente.',
        }.get(status, 'Confira a conta e a conexão com o Buffer.')
        raise BufferError(f'Buffer HTTP {status}: {detail}', status_code=status, retry_after=retry_after)

    @staticmethod
    def _json(response, *, write=False) -> dict:
        try:
            value = response.json()
            if isinstance(value, dict):
                return value
        except (ValueError, requests.RequestException):
            pass
        if write:
            raise BufferAmbiguousError('Buffer retornou formato inesperado após escrita. Confira o painel; não repita.') from None
        raise BufferError('Resposta inválida do Buffer.') from None

    def _graphql(self, query: str, variables: Optional[dict] = None, *, write=False) -> dict:
        response = self._request('POST', API_URL, write=write, headers={'Content-Type': 'application/json'},
                                 json={'query': query, 'variables': variables or {}})
        self._http_error(response, write=write)
        payload = self._json(response, write=write)
        data = payload.get('data')
        if payload.get('errors'):
            if write:
                # A partially executed mutation can yield both errors and data.
                result = (data or {}).get('createPost') if isinstance(data, dict) else None
                post = result.get('post') if isinstance(result, dict) else None
                remote_id = post.get('id') if isinstance(post, dict) else None
                raise BufferAmbiguousError('Buffer informou erro GraphQL após a tentativa de criação. Confira o painel antes de repetir.',
                                           remote_id=remote_id if isinstance(remote_id, str) else None)
            errors = payload['errors']
            first = errors[0] if isinstance(errors, list) and errors else {}
            msg = first.get('message') if isinstance(first, dict) else None
            raise BufferError('Consulta GraphQL rejeitada: ' + self._sanitize(msg))
        if not isinstance(data, dict):
            cls = BufferAmbiguousError if write else BufferError
            raise cls('Buffer não retornou os dados esperados.' + (' Confira o painel antes de repetir.' if write else ''))
        return data

    def list_organizations(self) -> list[dict]:
        data = self._graphql('query Organizations { account { organizations { id name } } }')
        account = data.get('account')
        orgs = account.get('organizations') if isinstance(account, dict) else None
        if not isinstance(orgs, list) or any(not isinstance(x, dict) or not x.get('id') for x in orgs):
            raise BufferError('Lista de organizações inválida.')
        return orgs

    def list_channels(self, organization_id: str, service: Optional[str] = 'tiktok') -> list[dict]:
        organization_id = _require_string(organization_id, 'ID da organização')
        data = self._graphql('query Channels($input: ChannelsInput!) { channels(input: $input) { ' + _CHANNEL_FIELDS + ' } }',
                             {'input': {'organizationId': organization_id}})
        channels = data.get('channels')
        if not isinstance(channels, list) or any(not isinstance(x, dict) or not x.get('id') for x in channels):
            raise BufferError('Lista de canais inválida.')
        if service is None:
            return channels
        return [c for c in channels if str(c.get('service', '')).lower() == service.lower()]

    def get_channel(self, channel_id: str) -> dict:
        channel_id = _require_string(channel_id, 'ID do canal')
        data = self._graphql('query Channel($input: ChannelInput!) { channel(input: $input) { ' + _CHANNEL_FIELDS + ' } }',
                             {'input': {'id': channel_id}})
        channel = data.get('channel')
        if not isinstance(channel, dict) or channel.get('id') != channel_id:
            raise BufferError('Canal não encontrado ou resposta inesperada.')
        return channel

    def _asset(self, response, size: int) -> dict:
        result = self._json(response, write=True)
        asset_id = result.get('id')
        if result.get('status') == 'failed':
            raise BufferError('Buffer não conseguiu processar o vídeo.')
        if (not isinstance(asset_id, str) or not asset_id.strip()
                or result.get('status') != 'ready' or result.get('type') != 'video'
                or (result.get('size') is not None and result.get('size') != size)):
            raise BufferAmbiguousError('Upload concluído sem confirmação de vídeo pronto; verifique o Buffer antes de continuar.',
                                       remote_id=asset_id if isinstance(asset_id, str) else None)
        return result

    @staticmethod
    def _offset(response, *, expected_max: int) -> int:
        try:
            offset = int(response.headers['Upload-Offset'])
            if not 0 <= offset <= expected_max:
                raise ValueError
        except (KeyError, TypeError, ValueError):
            raise BufferAmbiguousError('Buffer retornou posição de upload inválida. Interrompido com segurança.') from None
        return offset

    def _resume_offset(self, location: str, size: int) -> int:
        """HEAD identifies accepted bytes, not the asset id from the final response."""
        try:
            response = self._request('HEAD', location, headers={'Tus-Resumable': '1.0.0'})
            self._http_error(response)
            offset = self._offset(response, expected_max=size)
        except BufferError:
            raise BufferAmbiguousError('Não foi possível confirmar o progresso do upload. Verifique o Buffer.') from None
        if offset == size:
            raise BufferAmbiguousError('Buffer pode ter recebido todo o vídeo, mas não confirmou o ID do asset. Verifique o painel; não reenvie automaticamente.')
        return offset

    def upload_video(self, file_path: str | os.PathLike, organization_id: str) -> dict:
        """Upload local video and return confirmed ready asset, never publish.

        Small files stream in one tus creation-with-upload call. Large files
        use bounded chunks and HEAD to recover exact offsets without guessing.
        A lost final response needs manual reconciliation rather than duplicate.
        """
        organization_id = _require_string(organization_id, 'ID da organização')
        path = Path(file_path)
        if path.suffix.lower() not in VIDEO_EXTENSIONS or not path.is_file():
            raise BufferError('Selecione um arquivo de vídeo local suportado e existente.')
        try:
            file = path.open('rb')
        except OSError:
            raise BufferError('Não foi possível abrir o vídeo local.') from None
        with file:
            size = os.fstat(file.fileno()).st_size
            if not 0 < size <= MAX_VIDEO_BYTES:
                raise BufferError('Vídeo vazio ou maior que o limite de 1 GB do Buffer.')
            headers = {'Tus-Resumable': '1.0.0', 'Upload-Length': str(size),
                       'Upload-Metadata': _metadata(path.name, organization_id),
                       'Content-Type': 'application/offset+octet-stream'}
            if size <= SINGLE_UPLOAD_LIMIT:
                response = self._request('POST', UPLOAD_URL, write=True, timeout=(15, 300),
                                         headers={**headers, 'Content-Length': str(size)}, data=file)
                self._http_error(response, write=True)
                if response.status_code != 201:
                    raise BufferAmbiguousError('Resposta inesperada do Buffer após o upload. Confira o painel.')
                return self._asset(response, size)
            response = self._request('POST', UPLOAD_URL, write=True, headers={**headers, 'Content-Length': '0'}, data=b'')
            self._http_error(response, write=True)
            if response.status_code != 201:
                raise BufferAmbiguousError('Buffer não confirmou a criação do upload.')
            location = _safe_upload_location(response.headers.get('Location'))
            offset = 0
            if 'Upload-Offset' in response.headers and self._offset(response, expected_max=size) != 0:
                raise BufferAmbiguousError('Upload novo não começou na posição esperada.')
            consecutive_failures = 0
            while offset < size:
                file.seek(offset)
                expected = min(CHUNK_SIZE, size - offset)
                chunk = file.read(expected)
                if len(chunk) != expected:
                    raise BufferError('Arquivo local foi alterado durante o upload.')
                target = offset + expected
                try:
                    response = self._request('PATCH', location, write=True, timeout=(15, 300),
                                             headers={'Tus-Resumable': '1.0.0', 'Upload-Offset': str(offset),
                                                      'Content-Type': 'application/offset+octet-stream',
                                                      'Content-Length': str(expected)}, data=chunk)
                    self._http_error(response, write=True)
                except BufferAmbiguousError:
                    new_offset = self._resume_offset(location, size)
                    if not offset <= new_offset <= target:
                        raise BufferAmbiguousError('Posição do upload mudou inesperadamente; não será retomado.') from None
                    consecutive_failures = consecutive_failures + 1 if new_offset == offset else 0
                    if consecutive_failures >= 3:
                        raise BufferAmbiguousError('Upload não avançou após tentativas verificadas. Verifique o Buffer.') from None
                    offset = new_offset
                    continue
                if target == size and response.status_code == 200:
                    return self._asset(response, size)
                if target == size or response.status_code != 204:
                    raise BufferAmbiguousError('Buffer não confirmou a conclusão do upload com o asset.')
                new_offset = self._offset(response, expected_max=size)
                if new_offset != target:
                    raise BufferAmbiguousError('Buffer confirmou um número de bytes diferente do enviado.')
                offset = new_offset
                consecutive_failures = 0
        raise BufferAmbiguousError('Upload terminou sem confirmação do asset.')

    def create_post(self, channel_id: str, asset_id: str, text: str = '', *, draft: bool = True,
                    due_at=None, scheduling_type: str = 'automatic',
                    is_ai_generated: Optional[bool] = None, is_branded_content: Optional[bool] = None,
                    is_brand_organic: Optional[bool] = None, organization_id: Optional[str] = None) -> dict:
        """Create an explicit non-publishing draft, or an explicitly timed future post.

        No retries, queue-next/immediate modes, or fallback to another channel.
        If uncertain, an exception includes .ambiguous=True and, when known,
        .remote_id. Persist that state and reconcile rather than creating again.
        """
        channel_id = _require_string(channel_id, 'ID do canal')
        asset_id = _require_string(asset_id, 'ID do vídeo')
        if type(draft) is not bool:
            raise BufferError('Modo de rascunho precisa ser verdadeiro ou falso.')
        if not isinstance(text, str):
            raise BufferError('Legenda inválida.')
        if scheduling_type not in ('automatic', 'notification'):
            raise BufferError('Modo de publicação inválido.')
        if draft and due_at is not None:
            raise BufferError('Rascunho não aceita horário de publicação.')
        scheduled = None if draft else _utc_schedule(due_at)
        flags = {'isAiGenerated': is_ai_generated, 'isBrandedContent': is_branded_content,
                 'isBrandOrganic': is_brand_organic}
        if any(v is not None and type(v) is not bool for v in flags.values()):
            raise BufferError('As declarações de IA/publicidade precisam ser booleanas.')
        if is_brand_organic and is_branded_content:
            raise BufferError('Escolha apenas uma classificação de conteúdo comercial.')
        if not draft and scheduling_type == 'notification' and (is_branded_content or is_brand_organic):
            raise BufferError('A Buffer não aplica essas declarações comerciais em posts por notificação; use publicação automática ou rascunho e revise manualmente.')
        channel = self.get_channel(channel_id)
        if str(channel.get('service', '')).lower() != 'tiktok':
            raise BufferError('O canal selecionado não é TikTok.')
        if organization_id is not None and channel.get('organizationId') != _require_string(organization_id, 'ID da organização'):
            raise BufferError('Canal não pertence à organização selecionada.')
        if channel.get('isLocked') is not False:
            raise BufferError('Canal bloqueado ou status indisponível.')
        if channel.get('isDisconnected') is not False:
            raise BufferError('Canal desconectado ou status indisponível.')
        if not draft and 'scheduleUpdates' not in (channel.get('allowedActions') or []):
            raise BufferError('O canal não informa permissão de agendamento.')
        if not draft and channel.get('isQueuePaused') is not False:
            raise BufferError('A fila do canal está pausada ou não confirmada.')
        # Re-check time after channel request, so a slow lookup does not result in past schedule.
        if not draft:
            scheduled = _utc_schedule(scheduled)
        inputs = {'channelId': channel_id, 'assets': [{'video': {'id': asset_id}}], 'text': text,
                  'schedulingType': scheduling_type, 'mode': 'addToQueue' if draft else 'customScheduled',
                  'saveToDraft': draft, 'needsApproval': False}
        if scheduled:
            inputs['dueAt'] = scheduled
        flags = {k: v for k, v in flags.items() if v is not None}
        if flags:
            inputs['metadata'] = {'tiktok': flags}
        data = self._graphql('mutation CreateTikTokPost($input: CreatePostInput!) { createPost(input: $input) { __typename ... on PostActionSuccess { post { '
                             + _POST_FIELDS + ' } } ... on MutationError { message } } }',
                             {'input': inputs}, write=True)
        result = data.get('createPost')
        if not isinstance(result, dict):
            raise BufferAmbiguousError('Buffer não confirmou a criação do post. Confira o painel.')
        typename = result.get('__typename')
        if typename != 'PostActionSuccess':
            if typename in {'InvalidInputError', 'UnauthorizedError', 'NotFoundError', 'ForbiddenError', 'LimitReachedError', 'ValidationError'}:
                raise BufferError('Criação recusada pelo Buffer: ' + self._sanitize(result.get('message')))
            raise BufferAmbiguousError('Buffer não confirmou a criação do post. Confira o painel antes de repetir.')
        post = result.get('post')
        post_id = post.get('id') if isinstance(post, dict) else None
        if not isinstance(post_id, str) or not post_id.strip():
            raise BufferAmbiguousError('Buffer retornou sucesso sem ID do post. Confira o painel antes de repetir.')
        if post.get('channelId') != channel_id:
            raise BufferAmbiguousError('Buffer retornou post em canal inesperado. Confira o painel.', remote_id=post_id)
        expected = {'draft'} if draft else {'scheduled'}
        if post.get('status') not in expected:
            raise BufferAmbiguousError('Post criado, mas o estado retornado diverge do solicitado. Confira o painel.', remote_id=post_id)
        if not draft:
            # Do not silently present a different scheduled time as successful.
            try:
                confirmed_due = datetime.fromisoformat(post['dueAt'].replace('Z', '+00:00'))
                requested_due = datetime.fromisoformat(scheduled.replace('Z', '+00:00'))
                if confirmed_due.tzinfo is None or abs((confirmed_due - requested_due).total_seconds()) >= 1:
                    raise ValueError
            except (KeyError, AttributeError, TypeError, ValueError):
                raise BufferAmbiguousError('Post criado, porém o horário não foi confirmado como solicitado. Confira o painel.', remote_id=post_id) from None
            if post.get('schedulingType') != scheduling_type:
                raise BufferAmbiguousError('Post criado com modo de publicação diferente do solicitado. Confira o painel.', remote_id=post_id)
        return post

    def get_post(self, post_id: str) -> dict:
        post_id = _require_string(post_id, 'ID do post')
        data = self._graphql('query PostStatus($input: PostInput!) { post(input: $input) { ' + _POST_FIELDS + ' } }',
                             {'input': {'id': post_id}})
        post = data.get('post')
        if not isinstance(post, dict) or post.get('id') != post_id or post.get('status') not in POST_STATES:
            raise BufferError('Buffer não retornou o estado reconhecido do post solicitado.')
        # Error details are not raw errors; scrub supplied key if ever echoed.
        if isinstance(post.get('error'), dict):
            post = {**post, 'error': {'message': self._sanitize(post['error'].get('message'))}}
        return post
