<?php declare(strict_types = 0);

namespace Modules\ClaudeAgent\Lib;

use CWebUser;

/**
 * Cliente HTTP do serviço local (agent_service.py). Envia o sessionid do usuário logado para que o
 * Claude e as alterações respeitem as permissões dele no Zabbix.
 */
class ServiceClient {

	private const TIMEOUT = 90;

	private static function config(): array {
		$file = dirname(__DIR__).'/config.php';
		$config = is_file($file) ? require $file : [];

		return [
			'url' => rtrim($config['url'] ?? (getenv('ZBX_CLAUDE_AGENT_URL') ?: 'http://127.0.0.1:8010'), '/'),
			'key' => $config['key'] ?? (string) getenv('ZBX_CLAUDE_AGENT_KEY')
		];
	}

	/**
	 * @return array  Resposta JSON do serviço, ou ['error' => mensagem].
	 */
	public static function request(string $method, string $path, ?array $body = null, array $query = []): array {
		$config = self::config();

		if ($config['key'] === '') {
			return ['error' => 'Módulo sem chave do serviço: crie o config.php a partir do config.example.php.'];
		}

		$headers = [
			'X-Agent-Key: '.$config['key'],
			'X-Zbx-User: '.CWebUser::$data['userid'],
			'X-Zbx-Token: '.CWebUser::$data['sessionid'],
			'Connection: close'
		];
		$options = [
			'method' => $method,
			'timeout' => self::TIMEOUT,
			'ignore_errors' => true,
			'follow_location' => 0
		];

		if ($body !== null) {
			$headers[] = 'Content-Type: application/json';
			$options['content'] = json_encode($body);
		}

		$options['header'] = implode("\r\n", $headers);
		$url = $config['url'].$path.($query ? '?'.http_build_query($query, '', '&') : '');
		$response = @file_get_contents($url, false, stream_context_create(['http' => $options]));

		if ($response === false) {
			return ['error' => 'Serviço do agente indisponível. Verifique se o agent_service.py está rodando.'];
		}

		$data = json_decode($response, true);
		$status = preg_match('#^HTTP/\S+\s+(\d{3})#', $http_response_header[0] ?? '', $match) ? (int) $match[1] : 0;

		if ($status !== 200 || !is_array($data)) {
			$detail = is_array($data) && is_string($data['detail'] ?? null) ? $data['detail'] : 'HTTP '.$status;

			return ['error' => $detail];
		}

		return $data;
	}
}
