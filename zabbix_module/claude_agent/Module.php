<?php declare(strict_types = 0);

namespace Modules\ClaudeAgent;

use APP,
	CMenuItem,
	Zabbix\Core\CModule;

class Module extends CModule {

	public function init(): void {
		APP::Component()->get('menu.main')
			->findOrAdd(_('Monitoring'))
			->getSubmenu()
			->add((new CMenuItem('Agente Claude'))->setAction('claude.agent.view'));
	}
}
