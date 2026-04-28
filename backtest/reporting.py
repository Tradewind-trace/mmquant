# -*- coding: utf-8 -*-
"""回测 HTML 报告输出。"""

from __future__ import annotations

from collections import defaultdict

from core.models import BacktestResult


def generate_html_report(result: BacktestResult, path: str, code: str, benchmark: str, start: str, end: str, initial_cash: float):
    """生成完整 HTML 回测报告。"""
    dates_js = [entry["date"] for entry in result.equity_curve]
    equity_js = [float(entry["equity"]) for entry in result.equity_curve]
    bench_js = [float(entry["equity"]) for entry in result.benchmark_curve] if result.benchmark_curve else []
    excess_js = [round(float(entry["excess"]) * 100, 4) for entry in result.excess_curve] if result.excess_curve else []

    trade_rows = ""
    for trade in result.trade_log:
        trade_rows += f"""<tr>
            <td>{trade['date']}</td><td>{trade.get('time', '')}</td>
            <td>{trade['code']}</td><td>{trade['action']}</td>
            <td>{trade['order_type']}</td><td>{trade['amount']}</td>
            <td>{trade['price']}</td><td>{trade['turnover']}</td>
            <td>{trade.get('fee', '')}</td><td>{trade.get('pnl', '')}</td>
        </tr>"""

    positions_by_date = defaultdict(list)
    for position in result.daily_positions:
        positions_by_date[position["date"]].append(position)

    position_rows = ""
    for date_key in sorted(positions_by_date.keys()):
        for idx, position in enumerate(positions_by_date[date_key]):
            pnl_class = "pos" if position["pnl"] >= 0 else "neg"
            date_cell = date_key if idx == 0 else ""
            position_rows += f"""<tr>
                <td>{date_cell}</td><td>{position['code']}</td>
                <td>{position['amount']}股</td><td>{position['close']}</td>
                <td>{position['market_value']}</td>
                <td class=\"{pnl_class}\">{position['pnl']}</td>
            </tr>"""

    html = f"""<!DOCTYPE html>
<html lang=\"zh-CN\">
<head>
<meta charset=\"UTF-8\">
<title>回测报告 - {code}</title>
<script src=\"https://cdn.jsdelivr.net/npm/echarts@5/dist/echarts.min.js\"></script>
<style>
* {{ margin:0; padding:0; box-sizing:border-box; }}
body {{ font-family: -apple-system, \"Microsoft YaHei\", sans-serif; background:#f5f7fa; color:#333; }}
.header {{ background:linear-gradient(135deg,#1a1a2e,#16213e); color:#fff; padding:30px 40px; }}
.header h1 {{ font-size:24px; margin-bottom:8px; }}
.header .meta {{ font-size:14px; color:#a0aec0; }}
.container {{ max-width:1400px; margin:20px auto; padding:0 20px; }}
.metrics {{ display:grid; grid-template-columns:repeat(6,1fr); gap:12px; margin-bottom:24px; }}
.metric {{ background:#fff; border-radius:8px; padding:16px; text-align:center; box-shadow:0 1px 3px rgba(0,0,0,0.08); }}
.metric .label {{ font-size:12px; color:#718096; margin-bottom:6px; }}
.metric .value {{ font-size:20px; font-weight:700; }}
.metric .value.pos {{ color:#e53e3e; }}
.metric .value.neg {{ color:#38a169; }}
.chart-box {{ background:#fff; border-radius:8px; padding:20px; margin-bottom:24px; box-shadow:0 1px 3px rgba(0,0,0,0.08); }}
.chart-box h2 {{ font-size:16px; margin-bottom:12px; color:#2d3748; }}
.table-box {{ background:#fff; border-radius:8px; padding:20px; margin-bottom:24px; box-shadow:0 1px 3px rgba(0,0,0,0.08); overflow-x:auto; }}
.table-box h2 {{ font-size:16px; margin-bottom:12px; color:#2d3748; }}
table {{ width:100%; border-collapse:collapse; font-size:13px; }}
th {{ background:#edf2f7; padding:10px 8px; text-align:left; font-weight:600; border-bottom:2px solid #cbd5e0; white-space:nowrap; }}
td {{ padding:8px; border-bottom:1px solid #e2e8f0; white-space:nowrap; }}
tr:hover {{ background:#f7fafc; }}
.pos {{ color:#e53e3e; }}
.neg {{ color:#38a169; }}
.tabs {{ display:flex; gap:0; margin-bottom:0; }}
.tab {{ padding:10px 24px; cursor:pointer; background:#edf2f7; border:none; font-size:14px; font-weight:600; color:#718096; border-radius:8px 8px 0 0; }}
.tab.active {{ background:#fff; color:#2d3748; }}
.tab-content {{ display:none; }}
.tab-content.active {{ display:block; }}
</style>
</head>
<body>
<div class=\"header\">
  <h1>策略回测报告</h1>
  <div class=\"meta\">标的：{code} | 基准：{benchmark} | 周期：{start} ~ {end} | 初始资金：{initial_cash:,.0f}元</div>
</div>
<div class=\"container\">
<div class=\"metrics\">
  <div class=\"metric\"><div class=\"label\">策略收益</div><div class=\"value {'pos' if result.total_return >= 0 else 'neg'}\">{result.total_return:.2%}</div></div>
  <div class=\"metric\"><div class=\"label\">策略年化收益</div><div class=\"value {'pos' if result.annual_return >= 0 else 'neg'}\">{result.annual_return:.2%}</div></div>
  <div class=\"metric\"><div class=\"label\">超额收益</div><div class=\"value {'pos' if result.excess_return >= 0 else 'neg'}\">{result.excess_return:.2%}</div></div>
  <div class=\"metric\"><div class=\"label\">基准收益</div><div class=\"value {'pos' if result.benchmark_return >= 0 else 'neg'}\">{result.benchmark_return:.2%}</div></div>
  <div class=\"metric\"><div class=\"label\">阿尔法</div><div class=\"value\">{result.alpha:.3f}</div></div>
  <div class=\"metric\"><div class=\"label\">贝塔</div><div class=\"value\">{result.beta:.3f}</div></div>
  <div class=\"metric\"><div class=\"label\">夏普比率</div><div class=\"value\">{result.sharpe_ratio:.3f}</div></div>
  <div class=\"metric\"><div class=\"label\">索提诺比率</div><div class=\"value\">{result.sortino_ratio:.3f}</div></div>
  <div class=\"metric\"><div class=\"label\">胜率</div><div class=\"value\">{result.win_rate:.1%}</div></div>
  <div class=\"metric\"><div class=\"label\">盈亏比</div><div class=\"value\">{result.profit_loss_ratio:.3f}</div></div>
  <div class=\"metric\"><div class=\"label\">最大回撤</div><div class=\"value neg\">{result.max_drawdown:.2%}</div></div>
  <div class=\"metric\"><div class=\"label\">信息比率</div><div class=\"value\">{result.information_ratio:.3f}</div></div>
</div>
<div class=\"metrics\">
  <div class=\"metric\"><div class=\"label\">日均超额收益</div><div class=\"value\">{result.daily_excess_return:.4%}</div></div>
  <div class=\"metric\"><div class=\"label\">超额最大回撤</div><div class=\"value\">{result.excess_max_drawdown:.2%}</div></div>
  <div class=\"metric\"><div class=\"label\">超额夏普比率</div><div class=\"value\">{result.excess_sharpe:.3f}</div></div>
  <div class=\"metric\"><div class=\"label\">日胜率</div><div class=\"value\">{result.daily_win_rate:.1%}</div></div>
  <div class=\"metric\"><div class=\"label\">盈利 / 亏损次数</div><div class=\"value\">{result.win_count} / {result.loss_count}</div></div>
  <div class=\"metric\"><div class=\"label\">策略 / 基准波动率</div><div class=\"value\">{result.strategy_volatility:.3f} / {result.benchmark_volatility:.3f}</div></div>
</div>
<div class=\"chart-box\">
  <h2>收益走势（策略 vs 沪深300 vs 超额收益）</h2>
  <div id=\"equityChart\" style=\"height:420px;\"></div>
</div>
<div class=\"tabs\">
  <button class=\"tab active\" onclick=\"switchTab('trades', this)\">交易详情</button>
  <button class=\"tab\" onclick=\"switchTab('positions', this)\">每日持仓&收益</button>
</div>
<div id=\"tab-trades\" class=\"tab-content active table-box\">
  <h2>交易详情</h2>
  <table>
    <thead><tr><th>日期</th><th>委托时间</th><th>标的</th><th>交易类型</th><th>下单类型</th><th>成交数量</th><th>成交价</th><th>成交额</th><th>手续费</th><th>平仓盈亏</th></tr></thead>
    <tbody>{trade_rows}</tbody>
  </table>
</div>
<div id=\"tab-positions\" class=\"tab-content table-box\">
  <h2>每日持仓&收益</h2>
  <table>
    <thead><tr><th>日期</th><th>标的</th><th>数量</th><th>收盘价/结算价</th><th>市值/价值</th><th>盈亏/逐笔浮盈</th></tr></thead>
    <tbody>{position_rows}</tbody>
  </table>
</div>
</div>
<script>
function switchTab(name, button) {{
  document.querySelectorAll('.tab-content').forEach(function(el) {{ el.classList.remove('active'); }});
  document.querySelectorAll('.tab').forEach(function(el) {{ el.classList.remove('active'); }});
  document.getElementById('tab-' + name).classList.add('active');
  button.classList.add('active');
}}

var dates = {dates_js};
var equity = {equity_js};
var bench = {bench_js};
var excess = {excess_js};
var strategyRet = equity.map(function(v) {{ return ((v / equity[0]) - 1) * 100; }});
var benchRet = bench.length > 0 ? bench.map(function(v) {{ return ((v / bench[0]) - 1) * 100; }}) : [];
var chart = echarts.init(document.getElementById('equityChart'));
var series = [{{ name:'策略收益', type:'line', data:strategyRet, lineStyle:{{width:2}}, itemStyle:{{color:'#e53e3e'}}, showSymbol:false }}];
if (benchRet.length > 0) {{
  series.push({{ name:'沪深300', type:'line', data:benchRet, lineStyle:{{width:2}}, itemStyle:{{color:'#3182ce'}}, showSymbol:false }});
}}
if (excess.length > 0) {{
  series.push({{ name:'超额收益', type:'line', data:excess, lineStyle:{{width:1.5, type:'dashed'}}, itemStyle:{{color:'#38a169'}}, showSymbol:false }});
}}
chart.setOption({{
  tooltip: {{
    trigger:'axis',
    formatter: function(params) {{
      var text = params[0].name + '<br/>';
      params.forEach(function(item) {{
        text += item.marker + item.seriesName + ': ' + item.value.toFixed(2) + '%<br/>';
      }});
      return text;
    }}
  }},
  legend: {{ top:0 }},
  grid: {{ left:'3%', right:'3%', bottom:'10%', containLabel:true }},
  xAxis: {{ type:'category', data:dates, axisLabel:{{rotate:30}} }},
  yAxis: {{ type:'value', axisLabel:{{formatter:'{{value}}%'}} }},
  dataZoom: [{{ type:'inside' }}, {{ type:'slider' }}],
  series: series
}});
window.addEventListener('resize', function() {{ chart.resize(); }});
</script>
</body>
</html>"""

    with open(path, "w", encoding="utf-8") as handle:
        handle.write(html)