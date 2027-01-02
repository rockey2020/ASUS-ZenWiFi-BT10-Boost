<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Cache-Control" content="no-store">
<link rel="icon" href="/images/favicon.png">
<title><#Web_Title#> - sing-box</title>
<link rel="stylesheet" href="/index_style.css">
<link rel="stylesheet" href="/form_style.css">
<link rel="stylesheet" href="/css/singbox.css">
<script src="/js/jquery.js"></script>
<script src="/state.js"></script>
<script src="/popup.js"></script>
<script src="/validator.js"></script>
<script src="/general.js"></script>
<script src="/help.js"></script>
<script src="/js/httpApi.js"></script>
<script defer src="/js/sbqr/sbqr.js"></script>
<script defer src="/js/singbox.js"></script>
</head>
<body class="bg" onunload="unload_body()">
<div id="TopBanner"></div>
<div id="Loading" class="popup_bg"></div>
<iframe name="hidden_frame" title="ASUS" hidden></iframe>
<form name="form" hidden>
<input type="hidden" name="current_page" value="Advanced_SingBox.asp">
<input type="hidden" name="next_page" value="Advanced_SingBox.asp">
<input type="hidden" name="preferred_lang" id="preferred_lang" value="<% nvram_get("preferred_lang"); %>">
<input type="hidden" name="firmver" value="<% nvram_get("firmver"); %>">
</form>
<table role="presentation" class="content sb-layout" align="center" cellpadding="0" cellspacing="0">
<tr>
<td width="17"></td>
<td width="202" valign="top">
<div id="mainMenu"></div>
<div id="subMenu"></div>
</td>
<td valign="top">
<div id="tabMenu" class="submenuBlock"></div>
<nav class="sb-mobile"><a href="/index.asp">&#8249; &#39318;&#39029;</a><a href="/Advanced_VPNClient_Content.asp">VPN</a></nav>
<main id="sb">
<header>
<div class="sb-heading">
<svg class="sb-cube" viewBox="0 0 48 48" fill="none" aria-hidden="true">
<path d="M24 3 43 13.5v21L24 45 5 34.5v-21Z" fill="#0c4865" stroke="#64d9ff" stroke-width="2"/>
<path d="M24 24 43 13.5 24 3 5 13.5Z" fill="#5fdfff"/>
<path d="M24 24 5 13.5v21L24 45Z" fill="#278bc2"/>
<path d="M14.5 8.3 33.5 19v10.7M5 24l19 10.5L43 24M24 24v21" stroke="#e2f9ff" stroke-width="2"/>
</svg>
<div>
<div class="sb-line sb-title">
<h1>sing-box</h1>
<button type="button" id="sb-core-open" aria-haspopup="dialog" aria-controls="sb-core" title="&#33258;&#21160;&#26816;&#26597;&#26032;&#29256;&#26412;&#65292;&#28857;&#20987;&#26597;&#30475;&#35814;&#24773;" hidden>
<span id="sb-version"></span><span id="sb-latest" aria-live="polite" hidden></span>
</button>
<button type="button" id="sb-core-prompt" aria-haspopup="dialog" aria-controls="sb-core" hidden>&#21319;&#32423;</button>
</div>
<p class="sb-line" id="sb-client-summary"><span id="sb-state" role="status">&#35835;&#21462;&#20013;</span><span id="sb-active"></span></p>
<p class="sb-line" id="sb-srv-summary" hidden><span id="sb-srv-state" role="status">&#35835;&#21462;&#20013;</span><span id="sb-srv-active"></span></p>
</div>
</div>
<div class="sb-line" id="sb-client-tools">
<button id="sb-restart" disabled><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20 11a8 8 0 1 0-2 6M20 4v7h-7"/></svg>&#37325;&#21551;</button>
<button id="sb-toggle" class="sb-primary" disabled>&#21551;&#29992;&#20195;&#29702;</button>
</div>
<div class="sb-line" id="sb-srv-tools" hidden><button id="sb-srv-stop" disabled>&#20840;&#37096;&#20572;&#29992;</button></div>
</header>
<dialog id="sb-decision" aria-labelledby="sb-decision-title" aria-describedby="sb-decision-text">
<h2 id="sb-decision-title"></h2>
<p id="sb-decision-text"></p>
<div class="sb-line sb-modal-actions">
<button type="button" id="sb-decision-cancel" autofocus>&#21462;&#28040;</button>
<button type="button" id="sb-decision-accept" class="sb-primary"></button>
</div>
</dialog>
<dialog id="sb-core" aria-labelledby="sb-core-title">
<div class="sb-line sb-between">
<h2 id="sb-core-title">&#20027;&#31243;&#24207;&#29256;&#26412;</h2>
<button id="sb-core-close" type="button" aria-label="&#20851;&#38381;&#23545;&#35805;&#26694;" autofocus>
<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12M6 18 18 6"/></svg>
</button>
</div>
<div id="sb-core-approval" hidden>
<div class="sb-core-body">
<div id="sb-core-question">
<span>&#24403;&#21069;&#29256;&#26412;<strong id="sb-core-from"></strong></span>
<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 12h16m-7-7 7 7-7 7"/></svg>
<span>&#26032;&#29256;&#26412;<strong id="sb-core-to"></strong></span>
</div>
<p>&#21319;&#32423;&#20250;&#37325;&#21551;&#24050;&#21551;&#29992;&#30340;&#20195;&#29702;&#21644;&#26381;&#21153;&#31471;&#65292;&#36830;&#25509;&#21487;&#33021;&#30701;&#26242;&#20013;&#26029;&#12290;&#33410;&#28857;&#12289;&#26381;&#21153;&#31471;&#21644;&#20998;&#27969;&#35774;&#32622;&#37117;&#20250;&#20445;&#30041;&#12290;</p>
</div>
<div class="sb-line sb-core-footer">
<button type="button" id="sb-core-cancel">&#21462;&#28040;</button>
<button type="button" class="sb-primary" id="sb-core-confirm">&#30830;&#35748;&#21319;&#32423;</button>
</div>
</div>
<div id="sb-core-details">
<div class="sb-core-body">
<p id="sb-core-status" role="status"></p>
<progress id="sb-core-progress" aria-label="&#20027;&#31243;&#24207;&#19979;&#36733;&#36827;&#24230;" max="100" hidden></progress>
<p id="sb-core-note"></p>
<p id="sb-core-error" role="alert" hidden></p>
</div>
<input type="file" id="sb-core-file" accept=".xz" hidden>
<div class="sb-line sb-core-footer" id="sb-core-actions">
<button type="button" id="sb-core-install" class="sb-primary" hidden>&#31435;&#21363;&#19979;&#36733;</button>
<button type="button" id="sb-core-check" hidden>&#26816;&#26597;&#29256;&#26412;</button>
<button type="button" id="sb-core-upload">&#31163;&#32447;&#23433;&#35013;</button>
<button type="button" id="sb-core-upgrade" class="sb-primary" hidden>&#21319;&#32423;</button>
</div>
</div>
</dialog>
<nav class="sb-tabs" aria-label="sing-box &#21151;&#33021;">
<button id="sb-client-tab" aria-pressed="true" aria-controls="sb-client">
<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="5" cy="5" r="3"/><circle cx="19" cy="8" r="3"/><circle cx="9" cy="19" r="3"/><path d="m8 6 8 1m1 4-6 6M6 8l2 8"/></svg>&#33410;&#28857;&#31649;&#29702;</button>
<button id="sb-route-tab" aria-pressed="false" aria-controls="sb-route-form">
<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 5h3c6 0 4 14 11 14h3m-4-4 4 4-4 4M4 19h3c6 0 4-14 11-14h3m-4-4 4 4-4 4"/></svg>&#27969;&#37327;&#31574;&#30053;</button>
<button id="sb-access-tab" aria-pressed="false" aria-controls="sb-access-form">
<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 7h10m6 0h2M3 17h2m6 0h10"/><circle cx="16" cy="7" r="3"/><circle cx="8" cy="17" r="3"/></svg>&#25509;&#20837;&#35774;&#32622;</button>
<button id="sb-srv-tab" aria-pressed="false" aria-controls="sb-srv">
<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="3" width="18" height="7" rx="2"/><rect x="3" y="14" width="18" height="7" rx="2"/><path d="M7 6.5h1M7 17.5h1"/></svg>&#26381;&#21153;&#31471;</button>
</nav>
<div id="sb-client">
<div id="sb-failed" role="alert" hidden>
&#21551;&#21160;&#22833;&#36133;&#26102; DNS &#19981;&#20250;&#22238;&#36864;&#30452;&#36830;&#12290;&#35831;&#26816;&#26597;&#33410;&#28857;&#21644;&#31471;&#21475;&#12290;&#26087;&#29256;&#22495;&#21517;&#33410;&#28857;&#38656;&#20808;&#20572;&#29992;&#20877;&#21551;&#29992;&#65292;&#20197;&#33719;&#21462;&#20837;&#21475; IP&#12290;&#21487;&#26597;&#30475;<a href="/Main_LogStatus_Content.asp">&#31995;&#32479;&#26085;&#24535;</a>&#12290;
</div>
<div id="sb-message" role="status" aria-atomic="true" hidden><span></span><button id="sb-retry" hidden>&#37325;&#26032;&#35835;&#21462;</button></div>
<div id="sb-draft" hidden><span role="status"></span><button type="button" id="sb-resume">&#36820;&#22238;&#20462;&#25913;</button></div>
<div id="sb-catalog">
<div id="sb-overview">
<button type="button" id="sb-to-access"><span>&#25509;&#20837;&#26041;&#24335;</span><b id="sb-mode-value">&#8212;</b></button>
<button type="button" id="sb-to-route"><span>&#27969;&#37327;&#31574;&#30053;</span><b id="sb-route-value">&#8212;</b></button>
<div><span>AdGuard Home &#183; &#19978;&#28216;</span><b id="sb-dns-value">&#8212;</b></div>
</div>
<section>
<div class="sb-line sb-between sb-toolbar">
<h2>&#33410;&#28857;&#21015;&#34920;<span id="sb-count"></span></h2>
<div class="sb-line">
<button type="button" id="sb-import-new" disabled>
<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3v12m-5-5 5 5 5-5M4 15v5h16v-5"/></svg>&#23548;&#20837;</button>
<button type="button" id="sb-new" class="sb-primary" disabled>
<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 4v16M4 12h16"/></svg>&#26032;&#22686;&#33410;&#28857;</button>
</div>
</div>
<p id="sb-node-roles" hidden>&#21508;&#22320;&#21306;&#21487;&#21516;&#26102;&#20351;&#29992;&#19981;&#21516;&#33410;&#28857;&#12290;&#20999;&#25442;&#20027;&#33410;&#28857;&#19981;&#24433;&#21709;&#22266;&#23450;&#20986;&#21475;&#12290;</p>
<div id="sb-find" hidden>
<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="10" cy="10" r="7"/><path d="m15 15 6 6"/></svg>
<input id="sb-search" type="search" aria-label="&#25353;&#21517;&#31216;&#12289;&#21327;&#35758;&#12289;&#22320;&#22336;&#12289;&#20013;&#36716;&#25110;&#22266;&#23450;&#22320;&#21306;&#26597;&#25214;&#33410;&#28857;" placeholder="&#25628;&#32034;&#33410;&#28857;&#12289;&#22320;&#22336;&#25110;&#22320;&#21306;" autocomplete="off" spellcheck="false">
</div>
<div class="sb-empty-panel" id="sb-empty" hidden>
<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="5" cy="5" r="3"/><circle cx="19" cy="8" r="3"/><circle cx="9" cy="19" r="3"/><path d="m8 6 8 1m1 4-6 6M6 8l2 8"/></svg>
<h3>&#28155;&#21152;&#31532;&#19968;&#20010;&#33410;&#28857;</h3><p>&#28857;&#20987;&#8220;&#23548;&#20837;&#8221;&#31896;&#36148;&#38142;&#25509;&#25110;&#35782;&#21035;&#20108;&#32500;&#30721;&#22270;&#29255;&#65292;&#20063;&#21487;&#25163;&#21160;&#26032;&#22686;&#12290;</p>
</div>
<fieldset id="sb-library" disabled>
<div id="sb-node-batch" hidden></div>
<div id="sb-nodes" role="list" aria-label="&#24050;&#20445;&#23384;&#30340;&#33410;&#28857;"></div>
</fieldset>
<div class="sb-empty-panel" id="sb-no-match" hidden><p>&#25214;&#19981;&#21040;&#21305;&#37197;&#30340;&#33410;&#28857;</p><button type="button" id="sb-clear-search">&#28165;&#31354;&#25628;&#32034;</button></div>
</section>
</div>
<form id="sb-route-form" hidden autocomplete="off">
<section>
<fieldset id="sb-route-edit" disabled>
<h2>&#27969;&#37327;&#31574;&#30053;<span id="sb-strategy-state"></span></h2>
<div class="sb-modes" role="radiogroup" aria-label="&#27969;&#37327;&#31574;&#30053;">
<label><input type="radio" name="strategy" value="global" checked><span>&#20840;&#23616;&#20195;&#29702;</span></label>
<label><input type="radio" name="strategy" value="regional"><span>&#22320;&#21306;&#20998;&#27969;</span></label>
</div>
<p id="sb-global">&#26410;&#21629;&#20013;&#33258;&#23450;&#20041;&#35268;&#21017;&#30340;&#20195;&#29702;&#27969;&#37327;&#36208;&#20027;&#33410;&#28857;&#12290;&#20999;&#22238;&#22320;&#21306;&#20998;&#27969;&#21487;&#32487;&#32493;&#20351;&#29992;&#24050;&#20445;&#23384;&#30340;&#22320;&#21306;&#35268;&#21017;&#12290;</p>
<div id="sb-regional" hidden>
<p>&#27599;&#20010;&#22320;&#21306;&#21487;&#29420;&#31435;&#36873;&#25321;&#20986;&#21475;&#12290;&#20999;&#25442;&#20027;&#33410;&#28857;&#26102;&#65292;&#21482;&#26377;&#8220;&#36319;&#38543;&#20027;&#33410;&#28857;&#8221;&#30340;&#35268;&#21017;&#20250;&#19968;&#36215;&#20999;&#25442;&#12290;</p>
<div class="sb-line sb-toolbar" id="sb-presets">
<span>&#24555;&#36895;&#35774;&#32622;</span>
<button type="button" id="sb-bypass-cn">&#22823;&#38470;&#30452;&#36830;&#65292;&#20854;&#20313;&#20195;&#29702;</button>
<button type="button" id="sb-proxy-cn">&#22823;&#38470;&#20195;&#29702;&#65292;&#20854;&#20313;&#30452;&#36830;</button>
</div>
<div class="sb-line sb-between">
<h3>&#22320;&#21306;&#35268;&#21017;<span id="sb-rule-count"></span></h3>
<button type="button" id="sb-add-rule">&#28155;&#21152;&#22320;&#21306;</button>
</div>
<div id="sb-rule-batch"></div>
<div id="sb-rules"></div>
<label id="sb-default"><b>&#20854;&#20182;&#22320;&#21306;&#21450;&#26410;&#30693;&#22320;&#22336;</b><select id="sb-fallback"></select></label>
<p class="sb-note">&#21516;&#19968;&#35831;&#27714;&#21629;&#20013;&#22810;&#20010;&#22320;&#21306;&#26102;&#65292;&#20195;&#29702;&#20248;&#20808;&#20110;&#30452;&#36830;&#12290;</p>
</div>
<details class="sb-policy" id="sb-device-policy">
<summary>&#35774;&#22791;&#20195;&#29702;<span id="sb-device-count"></span></summary>
<p>&#20027;&#23616;&#22495;&#32593;&#35774;&#22791;&#40664;&#35748;&#21551;&#29992;&#20195;&#29702;&#65292;&#21253;&#25324;&#26032;&#35774;&#22791;&#12290;&#20851;&#38381;&#21518;&#65292;&#35774;&#22791;&#36339;&#36807;&#36879;&#26126;&#20195;&#29702;&#65292;&#25163;&#21160;&#20195;&#29702;&#31471;&#21475;&#20063;&#20250;&#25298;&#32477;&#36830;&#25509;&#65292;&#35831;&#22312;&#35774;&#22791;&#19978;&#20851;&#38381;&#25163;&#21160;&#20195;&#29702;&#12290;DNS &#20173;&#30001; AdGuard Home &#22788;&#29702;&#12290;</p>
<div class="sb-line sb-filter">
<input type="search" class="sb-field" id="sb-device-search" aria-label="&#25628;&#32034;&#35774;&#22791;&#21517;&#31216;&#12289;IP &#25110;&#36755;&#20837; MAC &#22320;&#22336;" placeholder="&#25628;&#32034;&#35774;&#22791;&#25110;&#36755;&#20837; MAC" maxlength="128" spellcheck="false">
<button type="button" id="sb-device-refresh">&#21047;&#26032;</button>
</div>
<p class="sb-note" id="sb-device-status" role="status"></p>
<div id="sb-device-batch"></div>
<div id="sb-devices" aria-label="&#35774;&#22791;&#20195;&#29702;&#24320;&#20851;" role="group"></div>
<button type="button" id="sb-device-add" hidden>&#20851;&#38381;&#27492; MAC &#30340;&#20195;&#29702;</button>
<p class="sb-note">&#25353; MAC &#22320;&#22336;&#35782;&#21035;&#65292;&#26368;&#22810;&#20851;&#38381; 64 &#21488;&#12290;&#35774;&#22791;&#19981;&#22312;&#21015;&#34920;&#26102;&#21487;&#36755;&#20837; MAC &#22320;&#22336;&#65292;&#20363;&#22914; 02:AA:BB:CC:DD:EE&#12290;&#20351;&#29992;&#38543;&#26426; MAC &#30340;&#35774;&#22791;&#25442;&#22336;&#21518;&#38656;&#37325;&#26032;&#35774;&#32622;&#12290;</p>
</details>
<details class="sb-policy" id="sb-custom-policy">
<summary>&#33258;&#23450;&#20041;&#35268;&#21017;<span id="sb-custom-count"></span></summary>
<p>&#20840;&#23616;&#20195;&#29702;&#21644;&#22320;&#21306;&#20998;&#27969;&#37117;&#36866;&#29992;&#12290;&#21551;&#29992;&#20195;&#29702;&#30340;&#35774;&#22791;&#20808;&#25353;&#19979;&#21015;&#39034;&#24207;&#21305;&#37197;&#65292;&#39318;&#26465;&#21629;&#20013;&#21363;&#29983;&#25928;&#65292;&#26410;&#21629;&#20013;&#26102;&#27839;&#29992;&#19978;&#26041;&#31574;&#30053;&#12290;</p>
<div class="sb-line sb-between sb-policy-title">
<h3>&#22495;&#21517;&#25110; IP &#27573;</h3>
<button type="button" id="sb-add-custom">&#28155;&#21152;&#35268;&#21017;</button>
</div>
<p class="sb-note">&#21487;&#22312;&#31354;&#30333;&#35268;&#21017;&#20013;&#31896;&#36148;&#22810;&#20010;&#30446;&#26631;&#65292;&#27599;&#34892;&#19968;&#20010;&#65292;&#20849;&#29992;&#35813;&#34892;&#30340;&#20986;&#21475;&#12290;</p>
<div id="sb-custom-batch"></div>
<div id="sb-custom"></div>
<p class="sb-note">&#22495;&#21517;&#33258;&#21160;&#35206;&#30422;&#23376;&#22495;&#21517;&#65292;&#26080;&#38656;&#36890;&#37197;&#31526;&#12290;&#21487;&#21305;&#37197;&#25163;&#21160;&#20195;&#29702;&#20256;&#20837;&#30340;&#22495;&#21517;&#21644;&#36879;&#26126;&#20195;&#29702;&#33021;&#35782;&#21035;&#30340; HTTP&#12289;TLS&#12289;QUIC &#22495;&#21517;&#12290;&#26080;&#27861;&#35782;&#21035;&#26102;&#25353; IP &#21305;&#37197;&#12290;&#25903;&#25345;&#21333;&#20010; IPv4&#12289;IPv6 &#22320;&#22336;&#21450; CIDR &#32593;&#27573;&#12290;</p>
</details>
<div class="sb-line sb-sticky" id="sb-route-actions" hidden>
<button type="button" id="sb-route-reset">&#25764;&#38144;&#20462;&#25913;</button>
<button type="submit" class="sb-primary" id="sb-route-save">&#20445;&#23384;&#31574;&#30053;</button>
</div>
</fieldset>
</section>
<section id="sb-updates">
<div class="sb-line sb-between">
<h2>&#35268;&#21017;&#24211;</h2>
<button type="button" id="sb-update-all" disabled>
<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20 10a8 8 0 1 0-2 7M20 4v6h-6"/></svg><span>&#26816;&#26597;&#26356;&#26032;</span>
</button>
</div>
<p>&#22320;&#21306;&#20998;&#27969;&#36816;&#34892;&#26399;&#38388;&#65292;&#36335;&#30001;&#22120;&#26657;&#26102;&#21518;&#27599;&#22825;&#33258;&#21160;&#26816;&#26597;&#25152;&#26377;&#26469;&#28304;&#12290;</p>
<div class="sb-database" id="sb-geo">
<div><a href="https://db-ip.com" target="_blank" rel="noopener noreferrer">DB-IP</a><span id="sb-geo-version"></span></div>
<div class="sb-db-result"><p id="sb-geo-status" role="status"></p><p id="sb-geo-time"></p></div>
</div>
<div class="sb-database" id="sb-feeds" hidden>
<div><a href="https://github.com/DustinWin/ruleset_geodata" target="_blank" rel="noopener noreferrer">DustinWin</a> &#183; <a href="https://github.com/Loyalsoldier/geoip" target="_blank" rel="noopener noreferrer">Loyalsoldier</a><span id="sb-feeds-version"></span></div>
<div class="sb-db-result"><p id="sb-feeds-status" role="status"></p><p id="sb-feeds-time"></p></div>
</div>
</section>
</form>
<form id="sb-access-form" autocomplete="off" hidden>
<fieldset id="sb-access-edit" disabled>
<section>
<h2>&#25509;&#20837;&#26041;&#24335;</h2>
<div class="sb-modes" role="radiogroup" aria-label="&#25509;&#20837;&#26041;&#24335;">
<label><input type="radio" name="mode" value="both" checked><span>&#21516;&#26102;&#21551;&#29992;</span></label>
<label><input type="radio" name="mode" value="mixed"><span>&#25163;&#21160;&#20195;&#29702;</span></label>
<label><input type="radio" name="mode" value="transparent"><span>&#36879;&#26126;&#20195;&#29702;</span></label>
</div>
<p id="sb-auto">&#21551;&#29992;&#20195;&#29702;&#30340;&#20027;&#23616;&#22495;&#32593;&#35774;&#22791;&#33258;&#21160;&#25509;&#20837;&#12290;&#20844;&#32593; TCP &#21644; UDP &#27969;&#37327;&#25353;&#31574;&#30053;&#36716;&#21457;&#65292;&#20869;&#32593;&#27969;&#37327;&#20445;&#25345;&#30452;&#36830;&#12290;</p>
<div id="sb-manual">
<div class="sb-lan-info">
<span>&#20027;&#23616;&#22495;&#32593;&#22320;&#22336;</span>
<output id="sb-lan" aria-live="polite">&#27491;&#22312;&#33719;&#21462;&#8230;</output>
<small>&#33258;&#21160;&#36319;&#38543;&#36335;&#30001;&#22120;</small>
</div>
<label>&#20195;&#29702;&#31471;&#21475;<input id="sb-port" type="number" min="1024" max="65535" value="7890" required></label>
<p>&#21551;&#29992;&#20195;&#29702;&#30340;&#20027;&#23616;&#22495;&#32593;&#35774;&#22791;&#21487;&#20351;&#29992;&#27492;&#22320;&#22336;&#21644;&#31471;&#21475;&#36830;&#25509; HTTP &#25110; SOCKS5 &#20195;&#29702;&#65292;&#26080;&#38656;&#35748;&#35777;&#12290;</p>
</div>
<p id="sb-access-empty" hidden>&#35831;&#20808;&#20445;&#23384;&#19968;&#20010;&#33410;&#28857;&#65292;&#20877;&#35843;&#25972;&#20840;&#23616;&#25509;&#20837;&#26041;&#24335;&#12290;</p>
</section>
<div class="sb-actions" id="sb-access-actions" hidden>
<span id="sb-access-info">&#20462;&#25913;&#23558;&#24212;&#29992;&#21040;&#25152;&#26377;&#33410;&#28857;</span>
<div class="sb-line">
<button type="button" id="sb-access-reset">&#25764;&#38144;&#20462;&#25913;</button>
<button type="submit" class="sb-primary" id="sb-access-save">&#20445;&#23384;&#25509;&#20837;&#35774;&#32622;</button>
</div>
</div>
</fieldset>
<section>
<h2 class="sb-line"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3 4 6v6c0 4 4 8 8 9 4-1 8-5 8-9V6Z"/><path d="m8.5 11.5 2.5 2.5 5-5"/></svg>DNS &#19982;&#22320;&#22336;&#20998;&#37197;</h2>
<dl class="sb-info">
<div><dt>DNS &#36807;&#28388;</dt><dd>AdGuard Home</dd></div>
<div><dt>&#19978;&#28216; DoH</dt><dd>&#21551;&#29992;&#20195;&#29702;&#21518;&#32463;&#20027;&#33410;&#28857;&#26597;&#35810;&#65292;&#19981;&#21463;&#22320;&#21306;&#35268;&#21017;&#24433;&#21709;&#12290;&#20572;&#29992;&#21518;&#24674;&#22797;&#30452;&#36830;&#12290;</dd></div>
<div><dt>&#25925;&#38556;&#20445;&#25252;</dt><dd>&#20195;&#29702;&#25925;&#38556;&#26102;&#26242;&#20572;&#19978;&#28216;&#26597;&#35810;&#65292;&#36991;&#20813; DNS &#27844;&#28431;&#12290;</dd></div>
<div><dt>IP &#22320;&#22336;</dt><dd>&#21326;&#30805; DHCP</dd></div>
</dl>
<p>&#33410;&#28857;&#22495;&#21517;&#22312;&#21551;&#29992;&#20195;&#29702;&#21069;&#35299;&#26512;&#12290;&#37325;&#21551;&#20195;&#29702;&#21487;&#21047;&#26032;&#33410;&#28857;&#22320;&#22336;&#12290;</p>
</section>
</form>
<form id="sb-form" autocomplete="off" hidden>
<fieldset id="sb-edit" disabled>
<div class="sb-edit-head"><button id="sb-back" type="button">
<svg viewBox="0 0 24 24" aria-hidden="true"><path d="m14 5-7 7 7 7"/></svg>&#36820;&#22238;&#21015;&#34920;</button>
<strong id="sb-editing"></strong></div>
<section id="sb-editor">
<div class="sb-line sb-between sb-toolbar">
<h2>&#20986;&#21475;&#33410;&#28857;</h2>
<div class="sb-line">
<button id="sb-share" type="button">
<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="6" cy="12" r="3"/><circle cx="18" cy="5" r="3"/><circle cx="18" cy="19" r="3"/><path d="m9 11 6-4m-6 6 6 4"/></svg>&#20998;&#20139;
</button>
<button id="sb-import" type="button">
<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3v12m-5-5 5 5 5-5M4 15v5h16v-5"/></svg>&#23548;&#20837;&#33410;&#28857;
</button>
</div>
</div>
<p id="sb-edit-note"></p>
<div id="sb-fields">
<p id="sb-import-note" hidden></p>
<div class="sb-grid">
<label>&#20986;&#31449;&#21327;&#35758;<select id="sb-type">
<option value="vless">VLESS</option>
<option value="hysteria2">Hysteria 2</option>
</select></label>
<label>&#33410;&#28857;&#21517;&#31216;<span>&#21487;&#36873;</span><input id="sb-tag" maxlength="64" placeholder="&#33258;&#23450;&#20041;&#21517;&#31216;"></label>
<label>&#26381;&#21153;&#22120;&#22320;&#22336;<input id="sb-server" maxlength="253" required autocapitalize="off" spellcheck="false" placeholder="&#22495;&#21517;&#25110; IP &#22320;&#22336;"></label>
<label>&#26381;&#21153;&#22120;&#31471;&#21475;<input id="sb-server-port" type="number" required min="1" max="65535" placeholder="1 &#8211; 65535"></label>
<label id="sb-secret-row"><b id="sb-secret-title">UUID</b><span id="sb-secret-hint"></span>
<input type="password" id="sb-secret" maxlength="1024" autocomplete="new-password" spellcheck="false"></label>
<label id="sb-transport-row">&#20256;&#36755;&#26041;&#24335;<select id="sb-transport">
<option value="tcp">TCP</option><option value="ws">WebSocket</option><option value="http">HTTP / HTTP/2</option>
<option value="grpc">gRPC</option><option value="httpupgrade">HTTPUpgrade</option><option value="quic">QUIC</option>
</select></label>
<div id="sb-hy-transport" hidden>&#20256;&#36755;&#26041;&#24335;<div class="sb-field">QUIC &#183; TLS 1.3</div></div>
<label id="sb-path-row" hidden>&#35831;&#27714;&#36335;&#24452;<input id="sb-path" maxlength="1024" placeholder="/" spellcheck="false"></label>
<label id="sb-host-row" hidden>Host<input id="sb-host" placeholder="&#40664;&#35748;&#20351;&#29992;&#26381;&#21153;&#22120;&#22320;&#22336;" spellcheck="false"></label>
<label id="sb-http-method-row" hidden>HTTP &#26041;&#27861;<input id="sb-http-method" maxlength="128" placeholder="&#30001;&#20869;&#26680;&#36873;&#25321;" spellcheck="false"></label>
<label id="sb-service-name-row" hidden>gRPC &#26381;&#21153;&#21517;<input id="sb-service-name" maxlength="1024" placeholder="Service Name" spellcheck="false"></label>
<label id="sb-max-early-data-row" hidden>&#25552;&#21069;&#25968;&#25454;&#19978;&#38480;<span>&#23383;&#33410;</span><input id="sb-max-early-data" type="number" min="0" max="65535" placeholder="0"></label>
<label id="sb-early-data-header-name-row" hidden>&#25552;&#21069;&#25968;&#25454;&#35831;&#27714;&#22836;<input id="sb-early-data-header-name" maxlength="128" placeholder="Sec-WebSocket-Protocol" spellcheck="false"></label>
<label id="sb-idle-timeout-row" hidden>&#31354;&#38386;&#36229;&#26102;<input id="sb-idle-timeout" placeholder="&#20363;&#22914; 30s"></label>
<label id="sb-ping-timeout-row" hidden>&#25506;&#27979;&#36229;&#26102;<input id="sb-ping-timeout" placeholder="&#20363;&#22914; 15s"></label>
<label id="sb-permit-without-stream-row" class="sb-check" hidden><input id="sb-permit-without-stream" type="checkbox">&#26080;&#27963;&#21160;&#27969;&#26102;&#20173;&#25506;&#27979;&#65288;&#20165;&#23436;&#25972; gRPC &#20869;&#26680;&#65289;</label>
<label id="sb-headers-row" class="sb-wide" hidden>&#39069;&#22806;&#35831;&#27714;&#22836;<span>&#27599;&#34892;&#19968;&#26465;&#65292;&#37325;&#22797;&#21517;&#31216;&#21487;&#20256;&#22810;&#20010;&#20540;</span>
<textarea id="sb-headers" rows="2" placeholder="User-Agent: MyClient" spellcheck="false" autocapitalize="off" autocomplete="off"></textarea></label>
<label id="sb-server-ports-row" class="sb-wide" hidden>&#31471;&#21475;&#36339;&#36291;<span>&#22635;&#20889;&#21518;&#21487;&#30465;&#30053;&#19978;&#26041;&#21333;&#31471;&#21475;</span>
<input id="sb-server-ports" placeholder="&#20363;&#22914; 443, 20000-30000" spellcheck="false"></label>
<label id="sb-hop-interval-row" hidden>&#36339;&#36291;&#38388;&#38548;<input id="sb-hop-interval" placeholder="30s"></label>
<label id="sb-hop-interval-max-row" hidden>&#26368;&#22823;&#38388;&#38548;<span>&#38543;&#26426;&#36339;&#36291;</span><input id="sb-hop-interval-max" placeholder="&#30041;&#31354;&#20351;&#29992;&#22266;&#23450;&#38388;&#38548;"></label>
<label id="sb-up-mbps-row" hidden>&#19978;&#20256;&#24102;&#23485;<span>Mbps</span><input id="sb-up-mbps" type="number" min="0" max="10000" placeholder="&#33258;&#21160;&#65292;&#26368;&#39640; 10000"></label>
<label id="sb-down-mbps-row" hidden>&#19979;&#36733;&#24102;&#23485;<span>Mbps</span><input id="sb-down-mbps" type="number" min="0" max="10000" placeholder="&#33258;&#21160;&#65292;&#26368;&#39640; 10000"></label>
<label id="sb-obfs-row" hidden>&#28151;&#28102;&#26041;&#24335;<select id="sb-obfs"><option value="">&#20851;&#38381;</option><option value="salamander">Salamander</option><option value="gecko">Gecko</option></select></label>
<label id="sb-obfs-password-row" hidden>&#28151;&#28102;&#23494;&#30721;<input type="password" id="sb-obfs-password" maxlength="1024" autocomplete="new-password" spellcheck="false"></label>
<label id="sb-min-packet-size-row" hidden>&#26368;&#23567;&#21253;&#38271;<span>&#23383;&#33410;</span><input id="sb-min-packet-size" type="number" min="1" max="65535" placeholder="512"></label>
<label id="sb-max-packet-size-row" hidden>&#26368;&#22823;&#21253;&#38271;<span>&#23383;&#33410;</span><input id="sb-max-packet-size" type="number" min="1" max="65535" placeholder="1200"></label>
</div>
<div class="sb-grid sb-security">
<label id="sb-tls-row">&#36830;&#25509;&#23433;&#20840;<select id="sb-tls">
<option value="off">&#20851;&#38381; TLS</option><option value="tls">TLS</option><option value="reality">REALITY</option>
</select></label>
<label id="sb-flow-row" hidden>&#27969;&#25511;<select id="sb-flow">
<option value="">&#26080;</option><option>xtls-rprx-vision</option>
</select></label>
<label id="sb-sni-row" hidden>&#26381;&#21153;&#22120;&#21517;&#31216; (SNI)<input id="sb-sni" maxlength="253" placeholder="&#40664;&#35748;&#20351;&#29992;&#26381;&#21153;&#22120;&#22320;&#22336;" spellcheck="false"></label>
<label id="sb-fp-row" hidden>uTLS &#25351;&#32441;<select id="sb-fp">
<option value="">&#40664;&#35748;</option><option>chrome</option><option>firefox</option><option>safari</option><option>edge</option>
<option>ios</option><option>android</option><option>360</option><option>qq</option><option>random</option><option>randomized</option>
</select></label>
<label id="sb-key-row" hidden>REALITY &#20844;&#38053;<input id="sb-key" spellcheck="false" autocapitalize="off"></label>
<label id="sb-sid-row" hidden>Short ID<input id="sb-sid" maxlength="16" spellcheck="false"></label>
<label id="sb-alpn-preset-row" hidden>ALPN<select id="sb-alpn-preset">
<option value="">&#33258;&#21160;&#21327;&#21830;</option>
<option>h2</option><option>http/1.1</option><option>h3</option>
<option value="h2,http/1.1">h2, http/1.1</option><option value="http/1.1,h2">http/1.1, h2</option>
<option value="h3,h2">h3, h2</option><option value="h3,h2,http/1.1">h3, h2, http/1.1</option>
<option value="custom">&#33258;&#23450;&#20041;&#39034;&#24207;&#8230;</option>
</select></label>
<label id="sb-alpn-row" hidden>&#33258;&#23450;&#20041; ALPN<span>&#25353;&#20248;&#20808;&#32423;&#29992;&#36887;&#21495;&#20998;&#38548;</span><input id="sb-alpn" placeholder="&#20363;&#22914; h2, http/1.1" spellcheck="false" autocapitalize="off"></label>
<p id="sb-quic-note" class="sb-wide" hidden>QUIC &#20351;&#29992; TLS 1.3&#65292;&#19981;&#21551;&#29992; uTLS &#21644; REALITY&#12290;</p>
<p id="sb-alpn-note" class="sb-wide" hidden></p>
</div>
<details id="sb-tls-extra" class="sb-policy sb-options" hidden>
<summary>TLS &#39640;&#32423;&#35774;&#32622;<span>&#35777;&#20070;&#19982;&#25569;&#25163;</span></summary>
<div class="sb-grid">
<label id="sb-pin-row" class="sb-wide">&#35777;&#20070;&#20844;&#38053; SHA-256<span>SPKI</span><input id="sb-pin" spellcheck="false" placeholder="Base64 &#32534;&#30721;&#30340;&#20844;&#38053;&#25688;&#35201;" autocapitalize="off"></label>
<label id="sb-cert-hash-row" class="sb-wide" hidden>&#35777;&#20070; SHA-256<span>&#38543;&#20998;&#20139;&#38142;&#25509;&#20445;&#30041;</span><input id="sb-cert-hash" readonly spellcheck="false"></label>
<label id="sb-min-version-row">&#26368;&#20302; TLS &#29256;&#26412;<select id="sb-min-version"><option value="">&#40664;&#35748;</option><option>1.0</option><option>1.1</option><option>1.2</option><option>1.3</option></select></label>
<label id="sb-max-version-row">&#26368;&#39640; TLS &#29256;&#26412;<select id="sb-max-version"><option value="">&#40664;&#35748;</option><option>1.0</option><option>1.1</option><option>1.2</option><option>1.3</option></select></label>
<label id="sb-handshake-timeout-row">&#25569;&#25163;&#36229;&#26102;<input id="sb-handshake-timeout" placeholder="&#20363;&#22914; 10s"></label>
<label id="sb-disable-sni-row" class="sb-check"><input id="sb-disable-sni" type="checkbox">&#19981;&#21457;&#36865; SNI</label>
<label id="sb-cipher-suites-row" class="sb-wide">&#23494;&#30721;&#22871;&#20214;<span>TLS 1.2 &#21450;&#20197;&#19979;</span><input id="sb-cipher-suites" spellcheck="false" placeholder="&#22810;&#20010;&#21517;&#31216;&#29992;&#36887;&#21495;&#20998;&#38548;"></label>
<label id="sb-curve-preferences-row" class="sb-wide">&#26925;&#22278;&#26354;&#32447;&#20559;&#22909;<input id="sb-curve-preferences" spellcheck="false" placeholder="&#20363;&#22914; X25519, P256"></label>
</div>
</details>
<details id="sb-advanced" class="sb-policy sb-options">
<summary>&#32593;&#32476;&#19982;&#24615;&#33021;<span id="sb-network-label">UDP &#23553;&#35013;&#19982;&#22810;&#36335;&#22797;&#29992;</span></summary>
<div class="sb-grid">
<label>&#20801;&#35768;&#30340;&#27969;&#37327;<select id="sb-network"><option value="">TCP + UDP</option><option value="tcp">&#20165; TCP</option><option value="udp">&#20165; UDP</option></select></label>
<label id="sb-packet-encoding-row">UDP &#23553;&#35013;<select id="sb-packet-encoding">
<option value="auto">&#40664;&#35748; (XUDP)</option><option value="xudp">XUDP</option><option value="packetaddr">PacketAddr</option><option value="">&#20851;&#38381;</option>
</select></label>
<p id="sb-network-note" class="sb-wide" hidden>AdGuard Home &#30340;&#19978;&#28216; DoH &#38656;&#35201; TCP&#12290;&#20165; UDP &#30340;&#33410;&#28857;&#19981;&#33021;&#20316;&#20026;&#20027;&#33410;&#28857;&#12290;</p>
<label id="sb-mux-row">&#22810;&#36335;&#22797;&#29992;<select id="sb-mux">
<option value="">&#20851;&#38381;</option><option>h2mux</option><option>smux</option><option>yamux</option>
</select></label>
<label id="sb-tcp-fast-open-row" class="sb-check"><input id="sb-tcp-fast-open" type="checkbox">TCP &#24555;&#36895;&#25171;&#24320; (TFO)</label>
<label id="sb-padding-row" class="sb-check" hidden><input id="sb-padding" type="checkbox">&#22635;&#20805;&#25968;&#25454;&#21253;</label>
<label id="sb-max-connections-row" hidden>&#26368;&#22823;&#36830;&#25509;&#25968;<input id="sb-max-connections" type="number" min="0" max="65535" placeholder="&#33258;&#21160;"></label>
<label id="sb-min-streams-row" hidden>&#27599;&#26465;&#36830;&#25509;&#26368;&#23569;&#27969;&#25968;<input id="sb-min-streams" type="number" min="0" max="65535" placeholder="&#33258;&#21160;"></label>
<label id="sb-max-streams-row" hidden>&#27599;&#26465;&#36830;&#25509;&#26368;&#22810;&#27969;&#25968;<input id="sb-max-streams" type="number" min="0" max="65535" placeholder="&#19982;&#21069;&#20004;&#39033;&#20114;&#26021;"></label>
<label id="sb-bbr-profile-row" hidden>BBR &#31574;&#30053;<select id="sb-bbr-profile">
<option value="">&#40664;&#35748;</option><option value="standard">&#26631;&#20934;</option><option value="conservative">&#20445;&#23432;</option><option value="aggressive">&#28608;&#36827;</option></select></label>
<label id="sb-initial-packet-size-row" hidden>QUIC &#21021;&#22987;&#21253;&#38271;<span>&#23383;&#33410;</span><input id="sb-initial-packet-size" type="number" min="1200" max="65535"></label>
<label id="sb-max-concurrent-streams-row" hidden>&#26368;&#22823;&#24182;&#21457;&#27969;&#25968;<input id="sb-max-concurrent-streams" type="number" min="0" max="65535"></label>
<label id="sb-quic-idle-timeout-row" hidden>QUIC &#31354;&#38386;&#36229;&#26102;<input id="sb-quic-idle-timeout" placeholder="&#20363;&#22914; 30s"></label>
<label id="sb-keep-alive-period-row" hidden>&#20445;&#27963;&#38388;&#38548;<input id="sb-keep-alive-period" placeholder="&#20363;&#22914; 10s"></label>
<label id="sb-stream-receive-window-row" hidden>&#27969;&#25509;&#25910;&#31383;&#21475;<input id="sb-stream-receive-window" placeholder="&#23383;&#33410;&#25110;&#24102;&#21333;&#20301;&#65292;&#20363;&#22914; 4 MB"></label>
<label id="sb-connection-receive-window-row" hidden>&#36830;&#25509;&#25509;&#25910;&#31383;&#21475;<input id="sb-connection-receive-window" placeholder="&#23383;&#33410;&#25110;&#24102;&#21333;&#20301;&#65292;&#20363;&#22914; 8 MB"></label>
<label id="sb-disable-path-mtu-discovery-row" class="sb-check" hidden><input type="checkbox" id="sb-disable-path-mtu-discovery">&#20851;&#38381;&#36335;&#24452; MTU &#25506;&#27979;</label>
<label id="sb-disable-chrome-parrot-row" class="sb-check" hidden><input type="checkbox" id="sb-disable-chrome-parrot">&#20851;&#38381; Chrome QUIC &#27169;&#25311;</label>
<label id="sb-brutal-debug-row" class="sb-check" hidden><input type="checkbox" id="sb-brutal-debug">&#35760;&#24405; Brutal &#35843;&#35797;&#20449;&#24687;</label>
</div>
</details>
<p id="sb-reenter" hidden>&#36830;&#25509;&#20449;&#24687;&#24050;&#26356;&#25913;&#65292;&#35831;&#37325;&#26032;&#36755;&#20837;&#20973;&#25454;&#12290;</p>
</div>
</section>
<section>
<div class="sb-line sb-between sb-toolbar">
<h2>&#20013;&#36716;&#33410;&#28857;<span>&#21487;&#36873;</span></h2>
<button type="button" id="sb-add-relay">
<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 4v16M4 12h16"/></svg>&#28155;&#21152;&#20013;&#36716;
</button>
<div class="sb-line" id="sb-relay-tools" hidden>
<button type="button" id="sb-relay-share">&#20998;&#20139;</button>
<button type="button" id="sb-relay-import">&#23548;&#20837;</button>
<button type="button" id="sb-remove-relay">&#31227;&#38500;</button>
</div>
</div>
<div id="sb-relay-picker" class="sb-grid" hidden>
<label class="sb-wide">&#20013;&#36716;&#26469;&#28304;<select id="sb-relay-source" aria-describedby="sb-relay-note">
<option value="">&#29420;&#31435;&#37197;&#32622; &#183; &#25163;&#21160;&#22635;&#20889;&#25110;&#23548;&#20837;</option>
<optgroup label="&#24050;&#26377;&#33410;&#28857;" id="sb-relay-saved"></optgroup>
</select></label>
</div>
<p id="sb-relay-note" aria-live="polite">&#21487;&#36873;&#25321;&#24050;&#26377;&#33410;&#28857;&#65292;&#25110;&#21333;&#29420;&#22635;&#20889;&#20013;&#36716;&#37197;&#32622;&#12290;</p>
<fieldset id="sb-relay-fields" hidden disabled></fieldset>
</section>
<section id="sb-connect">
<div class="sb-line sb-between">
<h2>&#36830;&#25509;&#36335;&#24452;</h2>
<button type="button" id="sb-test">
<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M2 12h5l3-8 4 16 3-8h5"/></svg><span id="sb-test-label">&#27979;&#35797;&#36830;&#25509;</span>
</button>
</div>
<div id="sb-chain">
<span>&#36335;&#30001;&#22120;</span>
<span id="sb-via" hidden></span>
<span id="sb-exit"></span>
</div>
<p id="sb-test-result" role="status"></p>
<p>&#36890;&#36807;&#24403;&#21069;&#22635;&#20889;&#30340;&#33410;&#28857;&#35775;&#38382; www.gstatic.com/generate_204&#65292;&#27979;&#37327; HTTPS &#35831;&#27714;&#32791;&#26102;&#12290;&#27979;&#35797;&#19981;&#20250;&#20445;&#23384;&#37197;&#32622;&#25110;&#20999;&#25442;&#20195;&#29702;&#12290;</p>
</section>
<div class="sb-actions">
<label><input id="sb-enable" type="checkbox">&#20445;&#23384;&#21518;&#21551;&#29992;&#20195;&#29702;&#26381;&#21153;</label>
<div class="sb-line">
<button id="sb-reset" type="button" hidden>&#25764;&#38144;&#20462;&#25913;</button>
<button id="sb-check" type="button">&#26816;&#26597;&#37197;&#32622;</button>
<button type="submit" class="sb-primary" id="sb-save">&#20445;&#23384;&#37197;&#32622;</button>
</div>
</div>
</fieldset>
</form>
</div>
<div id="sb-srv" hidden>
<div id="sb-srv-alert" role="alert" hidden></div>
<div id="sb-srv-message" role="status" hidden></div>
<section id="sb-srv-catalog">
<div class="sb-line sb-between sb-toolbar">
<h2>&#26381;&#21153;&#31471;&#21015;&#34920;<span id="sb-srv-count"></span></h2>
<button id="sb-srv-new" class="sb-primary" disabled>
<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 4v16M4 12h16"/></svg>&#21019;&#24314;&#26381;&#21153;&#31471;
</button>
</div>
<p id="sb-srv-info">&#26381;&#21153;&#31471;&#29420;&#31435;&#36816;&#34892;&#12290;&#25345;&#26377;&#20973;&#25454;&#30340;&#35774;&#22791;&#21487;&#35775;&#38382;&#23478;&#24237;&#23616;&#22495;&#32593;&#12289;NAS&#12289;&#36335;&#30001;&#22120;&#31649;&#29702;&#39029;&#21644;&#20844;&#32593;&#12290;</p>
<p class="sb-empty-panel" id="sb-srv-empty" hidden>&#23578;&#26410;&#21019;&#24314;&#26381;&#21153;&#31471;&#12290;&#26032;&#20837;&#21475;&#40664;&#35748;&#20572;&#29992;&#65292;&#36873;&#25321;&#20027;&#23616;&#22495;&#32593;&#21363;&#21487;&#20808;&#22312;&#23478;&#20013;&#27979;&#35797;&#12290;</p>
<fieldset id="sb-srv-library" disabled>
<div id="sb-srv-batch" hidden></div>
<div id="sb-srv-list" role="list" aria-label="&#24050;&#20445;&#23384;&#30340;&#26381;&#21153;&#31471;"></div></fieldset>
</section>
<form id="sb-srv-form" autocomplete="off" hidden>
<fieldset id="sb-srv-fields">
<section>
<h2 id="sb-srv-title">&#21019;&#24314;&#26381;&#21153;&#31471;</h2>
<div class="sb-grid">
<label>&#21517;&#31216;<input id="sb-srv-name" maxlength="64" placeholder="&#20363;&#22914; &#23478;&#24237;&#23485;&#24102;" required></label>
<label>&#21327;&#35758;<select id="sb-srv-type">
<option value="reality">VLESS + Reality</option>
<option value="ws" selected>VLESS + WS + TLS</option>
<option value="hysteria2">Hysteria 2</option>
</select></label>
<label>&#30417;&#21548;&#33539;&#22260;<select id="sb-srv-scope">
<option value="lan">&#20027;&#23616;&#22495;&#32593; &#183; IPv4</option>
<option value="wan">&#20844;&#32593; &#183; &#20027; WAN IPv4</option>
</select></label>
<label>&#30417;&#21548;&#31471;&#21475;<span id="sb-srv-network">TCP</span><input id="sb-srv-port" type="number" required min="1024" max="65535" placeholder="1024 &#8211; 65535"></label>
<div class="sb-lan-info" id="sb-srv-lan-row"><span>&#23616;&#22495;&#32593;&#20998;&#20139;&#22320;&#22336;</span><output id="sb-srv-lan" aria-live="polite">&#27491;&#22312;&#33719;&#21462;&#8230;</output><small>&#22320;&#22336;&#21464;&#21270;&#21518;&#35831;&#37325;&#26032;&#20998;&#20139;</small></div>
<label id="sb-srv-host-row" hidden>&#20844;&#32593;&#20998;&#20139;&#22320;&#22336;<input disabled id="sb-srv-host" maxlength="253" required autocapitalize="off" spellcheck="false" placeholder="&#22495;&#21517;&#25110; IPv4 &#22320;&#22336;"></label>
<label id="sb-srv-sni-row" hidden>&#25569;&#25163;&#22495;&#21517; (SNI)<span>TCP 443</span><input id="sb-srv-sni" maxlength="253" placeholder="&#25903;&#25345; TLS 1.3 &#30340;&#20844;&#32593;&#22495;&#21517;" autocapitalize="off" spellcheck="false"></label>
<label id="sb-srv-path-row">WebSocket &#36335;&#24452;<input id="sb-srv-path" maxlength="128" placeholder="/connect" autocapitalize="off" spellcheck="false"></label>
</div>
<p id="sb-srv-auth"></p>
<p id="sb-srv-warning" hidden>&#21551;&#29992;&#21518;&#23558;&#24320;&#25918;&#20027; WAN &#30340;&#30417;&#21548;&#31471;&#21475;&#12290;&#20998;&#20139;&#22320;&#22336;&#35831;&#22635;&#20889;&#20844;&#32593; IPv4 &#25110; DDNS &#22495;&#21517;&#12290;&#33509;&#19978;&#32423;&#36335;&#30001;&#22120;&#25191;&#34892; NAT&#65292;&#35831;&#23558;&#21516;&#19968;&#31471;&#21475;&#36716;&#21457;&#21040;&#26412;&#36335;&#30001;&#22120;&#12290;</p>
<p id="sb-srv-error" role="alert" hidden></p>
</section>
<div class="sb-actions">
<label><input id="sb-srv-enable" type="checkbox">&#20445;&#23384;&#21518;&#21551;&#29992;&#27492;&#20837;&#21475;</label>
<div class="sb-line">
<button id="sb-srv-cancel" type="button">&#21462;&#28040;</button>
<button id="sb-srv-save" type="submit" class="sb-primary">&#20445;&#23384;</button>
</div>
</div>
</fieldset>
</form>
</div>
<dialog id="sb-dialog" aria-labelledby="sb-import-title">
<form id="sb-import-form" autocomplete="off">
<h2 id="sb-import-title">&#23548;&#20837;&#21333;&#20010;&#33410;&#28857;</h2>
<p>&#31896;&#36148; VLESS&#12289;Hysteria 2 &#20998;&#20139;&#38142;&#25509;&#25110;&#21333;&#20010;&#20986;&#31449; JSON&#12290;&#23436;&#25972;&#21452;&#36339;&#38142;&#25509;&#21644; Hiddify &#21452;&#36339;&#38142;&#25509;&#20250;&#21516;&#26102;&#22635;&#20837;&#20986;&#21475;&#21644;&#20013;&#36716;&#12290;</p>
<div class="sb-scan-tools">
<input id="sb-image" type="file" accept="image/png,image/jpeg,image/webp" hidden>
<button type="button" id="sb-upload" aria-describedby="sb-image-note">
<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="4" width="18" height="16" rx="2"/><circle cx="9" cy="9" r="2"/><path d="m4 18 5-5 3 3 4-5 5 6"/></svg>&#35782;&#21035;&#22270;&#29255;
</button>
<p id="sb-image-note">PNG&#12289;JPG &#25110; WebP&#65292;&#26368;&#22823; 8 MiB</p>
</div>
<p id="sb-scan-status" role="status" hidden></p>
<textarea id="sb-source" placeholder="&#22312;&#36825;&#37324;&#31896;&#36148;&#38142;&#25509;&#25110; JSON" rows="4" maxlength="131072" autofocus spellcheck="false" autocapitalize="off" aria-label="&#20998;&#20139;&#38142;&#25509;&#25110; JSON" required></textarea>
<label id="sb-import-cert-row" hidden>&#37197;&#22871;&#30340;&#20844;&#24320;&#35777;&#20070;&#65288;PEM&#65292;&#26368;&#22823; 2 KiB&#65289;&#12290;&#36335;&#30001;&#22120;&#20250;&#26680;&#23545;&#25351;&#32441;&#65292;&#20165;&#20445;&#23384;&#20844;&#38053;&#26657;&#39564;&#20540;&#21644;&#25351;&#32441;&#12290;
<input type="file" accept=".crt,.pem,.cer" id="sb-import-cert"></label>
<p id="sb-import-error" role="alert" hidden></p>
<div class="sb-line">
<button id="sb-cancel" type="button">&#21462;&#28040;</button>
<button type="submit" class="sb-primary">&#22635;&#20837;&#34920;&#21333;</button>
</div>
</form>
</dialog>
<dialog id="sb-share-dialog" aria-labelledby="sb-share-title">
<h2 id="sb-share-title">&#20998;&#20139;&#33410;&#28857;</h2>
<p id="sb-share-name"></p>
<p id="sb-srv-permission" class="sb-warning" hidden>&#25345;&#26377;&#20973;&#25454;&#30340;&#35774;&#22791;&#21487;&#35775;&#38382;&#25972;&#20010;&#23478;&#24237;&#23616;&#22495;&#32593;&#12289;NAS&#12289;&#36335;&#30001;&#22120;&#31649;&#29702;&#22320;&#22336;&#21644;&#20844;&#32593;&#12290;</p>
<div id="sb-chain-choice" hidden>
<label><input id="sb-include-relay" type="checkbox">&#21516;&#26102;&#20998;&#20139;&#20013;&#36716;&#33410;&#28857;</label>
<p id="sb-chain-note"></p>
</div>
<p class="sb-warning">&#20998;&#20139;&#20869;&#23481;&#21487;&#33021;&#21253;&#21547;&#23494;&#30721;&#25110; UUID&#65292;&#25343;&#21040;&#23427;&#20204;&#30340;&#20154;&#21487;&#20197;&#20351;&#29992;&#35813;&#33410;&#28857;&#12290;&#20165;&#21521;&#21487;&#20449;&#30340;&#20154;&#20998;&#20139;&#12290;</p>
<div id="sb-share-content" hidden>
<div id="sb-share-options" hidden>
<label id="sb-share-hop-row" hidden>&#20998;&#20139;&#20869;&#23481;<select id="sb-share-hop"></select></label>
<label id="sb-share-format-row">&#38142;&#25509;&#26684;&#24335;<select id="sb-share-format"></select></label>
</div>
<p id="sb-share-detail"></p>
<canvas id="sb-code" aria-label="&#33410;&#28857;&#20108;&#32500;&#30721;"></canvas>
<textarea id="sb-link" readonly rows="3" autocapitalize="off" autocomplete="off" spellcheck="false" aria-label="&#33410;&#28857;&#20998;&#20139;&#38142;&#25509;"></textarea>
<div id="sb-srv-export" hidden>
<div id="sb-srv-cert" hidden>
<p>&#35831;&#26680;&#23545;&#35777;&#20070;&#25351;&#32441;&#12290;&#23458;&#25143;&#31471;&#19981;&#25903;&#25345;&#22266;&#23450;&#25351;&#32441;&#26102;&#65292;&#21487;&#20351;&#29992;&#20844;&#24320;&#35777;&#20070;&#25110; sing-box &#20986;&#31449; JSON&#12290;&#35831;&#21247;&#36339;&#36807;&#35777;&#20070;&#39564;&#35777;&#12290;</p>
<textarea id="sb-srv-fingerprint" readonly rows="2" autocomplete="off" spellcheck="false" aria-label="&#35777;&#20070; SHA-256 &#25351;&#32441;"></textarea>
<div class="sb-line">
<button id="sb-download-cert" hidden>&#19979;&#36733;&#20844;&#24320;&#35777;&#20070;</button>
<button id="sb-download-hy2" hidden>&#19979;&#36733; Hysteria 2 &#37197;&#32622;</button>
</div>
<p id="sb-hy2-help" hidden>&#23448;&#26041;&#23458;&#25143;&#31471;&#38656;&#35201;&#20004;&#20221;&#25991;&#20214;&#12290;&#35831;&#23558;&#35777;&#20070;&#21644;&#37197;&#32622;&#25918;&#22312;&#21516;&#19968;&#30446;&#24405;&#65292;&#22312;&#35813;&#30446;&#24405;&#21152;&#36733;&#37197;&#32622;&#12290;SOCKS5 &#20165;&#30417;&#21548;&#26412;&#26426; 127.0.0.1:1080&#12290;</p>
</div>
<textarea id="sb-srv-json" aria-label="sing-box &#23458;&#25143;&#31471;&#20986;&#31449; JSON" readonly rows="4" autocomplete="off" spellcheck="false" hidden></textarea>
<div class="sb-line">
<button id="sb-srv-copy-pin">&#22797;&#21046;&#25351;&#32441;</button>
<button id="sb-srv-copy-json">&#22797;&#21046;&#20986;&#31449; JSON</button>
<button id="sb-srv-download-json">&#19979;&#36733;&#20986;&#31449; JSON</button>
</div>
</div>
<p>60 &#31186;&#21518;&#33258;&#21160;&#20851;&#38381;&#12290;&#21098;&#36148;&#26495;&#21644;&#24050;&#20445;&#23384;&#30340;&#25991;&#20214;&#35831;&#33258;&#34892;&#22949;&#21892;&#20445;&#31649;&#12290;</p>
</div>
<p id="sb-share-status" role="status" hidden></p>
<div class="sb-line sb-modal-actions">
<button id="sb-dismiss" autofocus>&#20851;&#38381;</button>
<button id="sb-reveal" class="sb-primary">&#26174;&#31034;&#38142;&#25509;&#21644;&#20108;&#32500;&#30721;</button>
<button id="sb-download" hidden>&#20445;&#23384;&#20108;&#32500;&#30721;</button>
<button id="sb-copy" class="sb-primary" hidden>&#22797;&#21046;&#38142;&#25509;</button>
</div>
</dialog>
</main>
</td>
<td width="10"></td>
</tr>
</table>
<div id="footer"></div>
</body>
</html>
