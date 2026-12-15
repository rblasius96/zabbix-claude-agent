<?php declare(strict_types = 0);

namespace Modules\ClaudeAgent\Actions;

use CController,
	CControllerResponseData,
	CWebUser,
	Modules\ClaudeAgent\Lib\ServiceClient;

/**
 * Endpoint AJAX do módulo: valida usuário/CSRF e repassa a operação ao serviço local.
 * Todos os valores chegam como texto no corpo JSON.
 */
class AgentApi extends CController {

	protected function init(): void {
		$this->setPostContentType(self::POST_CONTENT_TYPE_JSON);
	}

	protected function checkInput(): bool {
		$ret = $this->validateInput([
			'op' => 'required|in chat,poll,stop,quick,change,status',
			'message' => 'string',
			'session_id' => 'string',
			'model' => 'in haiku,sonnet,opus',
			'effort' => 'in low,medium,high',
			'concise' => 'in 0,1',
			'job_id' => 'string',
			'since' => 'int32',
			'name' => 'in problems,unavailable,events,maintenance,hosts,changes',
			'min_severity' => 'in 0,1,2,3,4,5',
			'host' => 'string',
			'hours' => 'in 1,6,24,72,168',
			'cid' => 'string',
			'what' => 'in get,confirm,cancel'
		]);

		if (!$ret) {
			$this->respond(['error' => 'Parâmetros inválidos.']);
		}

		return $ret;
	}

	protected function checkPermissions(): bool {
		return $this->getUserType() >= USER_TYPE_ZABBIX_USER && !CWebUser::isGuest();
	}

	protected function doAction(): void {
		$this->respond($this->forward());
	}

	private function forward(): array {
		// Os IDs entram na URL do serviço: só hexadecimal.
		$job_id = $this->getInput('job_id', '');
		$cid = $this->getInput('cid', '');

		if (($job_id !== '' && !ctype_xdigit($job_id)) || ($cid !== '' && !ctype_xdigit($cid))) {
			return ['error' => 'Identificador inválido.'];
		}

		switch ($this->getInput('op')) {
			case 'chat':
				return ServiceClient::request('POST', '/module/chat', [
					'message' => $this->getInput('message', ''),
					'session_id' => $this->getInput('session_id', '') ?: null,
					'model' => $this->getInput('model', 'sonnet'),
					'effort' => $this->getInput('effort', 'medium'),
					'concise' => $this->getInput('concise', '0') === '1'
				]);

			case 'poll':
				return ServiceClient::request('GET', '/module/chat/'.$job_id, null,
					['since' => $this->getInput('since', '0')]
				);

			case 'stop':
				return ServiceClient::request('POST', '/module/chat/'.$job_id.'/stop');

			case 'quick':
				return ServiceClient::request('GET', '/module/quick/'.$this->getInput('name', 'problems'), null, [
					'min_severity' => $this->getInput('min_severity', '2'),
					'host' => $this->getInput('host', ''),
					'hours' => $this->getInput('hours', '24')
				]);

			case 'change':
				return ServiceClient::request('POST',
					'/module/changes/'.$cid.'/'.$this->getInput('what', 'get')
				);

			default:
				return ServiceClient::request('GET', '/module/status');
		}
	}

	private function respond(array $data): void {
		$this->setResponse(new CControllerResponseData(['main_block' => json_encode($data)]));
	}
}
