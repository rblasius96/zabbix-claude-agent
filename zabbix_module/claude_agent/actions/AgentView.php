<?php declare(strict_types = 0);

namespace Modules\ClaudeAgent\Actions;

use APP,
	CController,
	CControllerResponseData,
	CCsrfTokenHelper,
	CWebUser;

class AgentView extends CController {

	protected function init(): void {
		$this->disableCsrfValidation();
	}

	protected function checkInput(): bool {
		return true;
	}

	protected function checkPermissions(): bool {
		return $this->getUserType() >= USER_TYPE_ZABBIX_USER && !CWebUser::isGuest();
	}

	protected function doAction(): void {
		$module = APP::ModuleManager()->getModule('claude_agent');

		$response = new CControllerResponseData([
			'path' => $module->getRelativePath(),
			'version' => $module->getVersion(),
			'userid' => CWebUser::$data['userid'],
			'csrf' => CCsrfTokenHelper::get('claude.agent.api'),
			'theme' => strpos(getUserTheme(CWebUser::$data), 'dark') === false ? 'light' : 'dark'
		]);
		$response->setTitle('Agente Claude');

		$this->setResponse($response);
	}
}
