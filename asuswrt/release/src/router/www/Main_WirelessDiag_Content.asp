<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Cache-Control" content="no-store">
<link rel="icon" href="/images/favicon.png">
<title>BT10 - Wireless Diagnostics</title>
<link rel="stylesheet" href="/index_style.css">
<link rel="stylesheet" href="/form_style.css">
<script src="/js/jquery.js"></script>
<script src="/state.js"></script>
<script src="/popup.js"></script>
<script src="/validator.js"></script>
<script src="/general.js"></script>
<script src="/help.js"></script>
<script src="/js/httpApi.js"></script>
<script defer src="/js/bt10-wireless-diag.js"></script>
<style>
.wd-layout #tabMenu { margin-bottom:0; }
.wd-mobile { display:none; }
#wd {
  background:#35434d; color:#f7f9fc; color-scheme:dark; width:760px;
  text-align:left; font:15px/1.55 system-ui,"Microsoft YaHei",sans-serif;
  border-radius:0 6px 6px 6px; overflow-wrap:anywhere;
}
#wd, #wd * { box-sizing:border-box; min-width:0; }
#wd [hidden] { display:none !important; }
#wd header, #wd section, #wd footer { padding:20px 26px; }
#wd header { background:#263642; border-radius:0 6px 0 0; }
#wd h1, #wd p { margin:0; padding:0; }
#wd h1 { font-size:22px; line-height:1.3; }
#wd p { font-size:14px; color:#cfdae2; margin-top:6px; }
#wd label { font-weight:600; cursor:pointer; }
#wd .wd-line { display:flex; align-items:center; gap:10px; }
#wd .wd-picker { margin-top:8px; }
#wd select, #wd button, #wd a {
  font:inherit; min-height:42px; color:inherit; background:#27343e; border:1px solid #8398a6;
  border-radius:5px; padding:8px 15px; cursor:pointer; text-decoration:none;
}
#wd select { flex:1; width:100%; padding:7px; }
#wd .wd-check { margin-top:20px; }
#wd input[type=checkbox] { width:18px; height:18px; margin:0; flex:none; accent-color:#53cfff; }
#wd :focus-visible { outline:2px solid #8feaff; outline-offset:3px; }
#wd #wd-start { color:#092331; background:#72d5fa; border-color:#72d5fa; font-weight:650; }
#wd :disabled { opacity:.55; cursor:default; }
#wd button:enabled:hover, #wd a:hover { filter:brightness(1.14); }
#wd .wd-actions { flex-wrap:wrap; margin-top:18px; }
#wd footer { background:#2c3943; border-radius:0 0 6px 6px; }
#wd #wd-status { font-weight:600; }
#wd #wd-status[data-tone=warn] { color:#ffcf97; }
#wd #wd-status[data-tone=ok] { color:#98eccd; }
#wd progress { width:100%; margin-top:12px; height:8px; accent-color:#72d5fa; }
#wd #wd-privacy { padding-top:14px; margin-top:15px; border-top:1px solid #526572; }
@media (max-width:997px) {
  body.bg { min-width:0; margin:0; padding:0; background:#1e2b35; }
  #TopBanner, #footer, .wd-layout #tabMenu, .wd-layout > tbody > tr > td:not(:nth-child(3)) { display:none; }
  .wd-layout > tbody > tr > td:nth-child(3) > div { margin-top:0 !important; }
  .wd-layout.content { width:100%; background:none; padding:0; table-layout:fixed; }
  .wd-mobile { display:flex; margin:auto; padding:14px 18px; justify-content:space-between; max-width:760px; }
  .wd-mobile a { font-size:15px; color:white; }
  #wd { width:100%; max-width:760px; margin:auto; }
  #wd header, #wd section, #wd footer { padding:16px; }
  #wd button, #wd a, #wd select { min-height:44px; }
}
@media (max-width:520px) {
  #wd .wd-picker, #wd .wd-actions { flex-direction:column; align-items:stretch; text-align:center; }
  #wd select { font-size:16px; }
}
</style>
</head>
<body class="bg" onunload="unload_body()">
<div id="TopBanner"></div>
<div id="Loading" class="popup_bg"></div>
<iframe name="hidden_frame" title="ASUS" hidden></iframe>
<form name="form" hidden>
<input type="hidden" name="current_page" value="Main_WirelessDiag_Content.asp">
<input type="hidden" name="next_page" value="Main_WirelessDiag_Content.asp">
<input type="hidden" name="preferred_lang" id="preferred_lang" value="<% nvram_get("preferred_lang"); %>">
<input type="hidden" name="firmver" value="<% nvram_get("firmver"); %>">
</form>
<table role="presentation" class="content wd-layout" align="center" cellpadding="0" cellspacing="0">
<tr>
<td width="17"></td>
<td width="202" valign="top"><div id="mainMenu"></div><div id="subMenu"></div></td>
<td valign="top">
<div id="tabMenu" class="submenuBlock"></div>
<nav class="wd-mobile"><a id="wd-home" href="/index.asp"></a><a href="/AiMesh.asp">AiMesh</a></nav>
<main id="wd">
<header><h1 id="wd-title"></h1><p id="wd-about"></p></header>
<section>
<label for="wd-node" id="wd-label"></label>
<div class="wd-line wd-picker">
<select id="wd-node" disabled></select>
<button id="wd-refresh" type="button" disabled></button>
</div>
<label class="wd-line wd-check">
<input type="checkbox" id="wd-fresh" checked disabled><span id="wd-mode"></span>
</label>
<p id="wd-hint"></p>
<div class="wd-line wd-actions">
<button id="wd-start" type="button" disabled></button>
<a id="wd-again" hidden></a>
</div>
</section>
<footer>
<div role="status" aria-live="polite">
<div id="wd-status"></div>
<p id="wd-probe" hidden></p>
</div>
<progress id="wd-progress" aria-labelledby="wd-status" hidden></progress>
<p id="wd-privacy"></p>
</footer>
</main>
</td>
<td width="10"></td>
</tr>
</table>
<div id="footer"></div>
</body>
</html>
