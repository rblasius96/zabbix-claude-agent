<?php declare(strict_types = 0);

/**
 * @var CView $this
 * @var array $data
 */

$assets = $data['path'].'/assets';
$version = '?v='.urlencode($data['version']);

$script = static function (string $src, ?string $integrity = null): CTag {
	$tag = (new CTag('script', true))->setAttribute('src', $src);

	if ($integrity !== null) {
		$tag->setAttribute('integrity', $integrity)->setAttribute('crossorigin', 'anonymous');
	}

	return $tag;
};

(new CHtmlPage())
	->setTitle('Agente Claude')
	->addItem((new CTag('link'))
		->setAttribute('rel', 'stylesheet')
		->setAttribute('href', $assets.'/css/agent.css'.$version)
	)
	->addItem((new CDiv())
		->setId('claude-agent')
		->setAttribute('data-theme', $data['theme'])
		->setAttribute('data-user', $data['userid'])
		->setAttribute('data-csrf', $data['csrf'])
	)
	->addItem($script('https://cdn.jsdelivr.net/npm/marked@18.4.1/lib/marked.umd.js',
		'sha384-SJ+I3dJg+sJEce9OVHQmvC9rdBsK1s2PWpTgyRszuNqNkiAqsN0HivO/4vjD7EE9'
	))
	->addItem($script('https://cdn.jsdelivr.net/npm/dompurify@3.5.1/dist/purify.min.js',
		'sha384-0wW2WsM7JTc/TTsxe+kNSzU+dvZH64ADzDeTAofsegjyZ0zHFqR13c2PNlRYidAV'
	))
	->addItem($script($assets.'/js/agent.js'.$version))
	->show();
