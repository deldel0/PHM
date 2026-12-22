const ReportSearchController = {
    monthRequestId: 0,
    modelRequestId: 0,
    stationRequestId: 0,
    searchRequestId: 0,

    async requestJson(url) {
        const response = await fetch(url);
        const payload = await response.json();
        if (!response.ok) {
            throw new Error(payload.error || `HTTP ${response.status}`);
        }
        return payload;
    },

    setStatus(message, isError) {
        const status = document.getElementById('report-search-status');
        status.textContent = message;
        status.className = isError ? 'text-xs text-rose-600' : 'text-xs text-slate-500';
    },

    updateSearchButton() {
        const reportTypeSelect = document.getElementById('report-type-select');
        const yearSelect = document.getElementById('report-year-select');
        const monthSelect = document.getElementById('report-month-select');
        const modelSelect = document.getElementById('report-model-select');
        const stationSelect = document.getElementById('report-station-select');
        const serialInput = document.getElementById('report-serial-input');
        document.getElementById('btn-search-report').disabled = yearSelect.disabled
            || !reportTypeSelect.value
            || !yearSelect.value
            || monthSelect.disabled
            || !monthSelect.value
            || modelSelect.disabled
            || !modelSelect.value
            || stationSelect.disabled
            || !stationSelect.value
            || !serialInput.value.trim();
    },

    populateSelect(select, values, placeholder) {
        select.replaceChildren();
        const placeholderOption = document.createElement('option');
        placeholderOption.value = '';
        placeholderOption.textContent = placeholder;
        select.appendChild(placeholderOption);
        values.forEach(value => {
            const option = document.createElement('option');
            option.value = value;
            option.textContent = value;
            select.appendChild(option);
        });
        select.disabled = values.length === 0;
    },

    async loadYears() {
        const yearSelect = document.getElementById('report-year-select');
        try {
            const payload = await this.requestJson('/api/reports/years');
            this.populateSelect(yearSelect, payload.years, '選擇年份');
            this.setStatus(
                payload.years.length ? '請先選擇年份。' : '目前沒有可用的年份資料。',
                false
            );
        } catch (error) {
            this.populateSelect(yearSelect, [], '無法載入年份');
            this.setStatus(`載入年份失敗：${error.message}`, true);
        }
    },

    async loadMonths(year) {
        const requestId = ++this.monthRequestId;
        this.modelRequestId += 1;
        this.stationRequestId += 1;
        this.searchRequestId += 1;
        const monthSelect = document.getElementById('report-month-select');
        const modelSelect = document.getElementById('report-model-select');
        const stationSelect = document.getElementById('report-station-select');
        document.getElementById('btn-search-report').disabled = true;
        this.populateSelect(monthSelect, [], year ? '載入月份中...' : '請先選擇年份');
        this.populateSelect(modelSelect, [], '請先選擇月份');
        this.populateSelect(stationSelect, [], '請先選擇機種');
        document.getElementById('report-search-result').classList.add('hidden');
        if (!year) {
            this.setStatus('請先選擇年份。', false);
            return;
        }

        monthSelect.disabled = true;
        this.setStatus('正在載入月份...', false);
        try {
            const payload = await this.requestJson(
                `/api/reports/months?year=${encodeURIComponent(year)}`
            );
            if (requestId !== this.monthRequestId) return;
            this.populateSelect(monthSelect, payload.months, '選擇月份');
            this.setStatus(
                payload.months.length ? '已載入月份，請選擇月份。' : '此年份沒有月份資料。',
                false
            );
        } catch (error) {
            if (requestId !== this.monthRequestId) return;
            this.populateSelect(monthSelect, [], '無法載入月份');
            this.setStatus(`載入月份失敗：${error.message}`, true);
        }
    },

    async loadModels(year, month, reportType) {
        const requestId = ++this.modelRequestId;
        this.stationRequestId += 1;
        this.searchRequestId += 1;
        const modelSelect = document.getElementById('report-model-select');
        const stationSelect = document.getElementById('report-station-select');
        document.getElementById('btn-search-report').disabled = true;
        this.populateSelect(modelSelect, [], month ? '載入機種中...' : '請先選擇月份');
        this.populateSelect(stationSelect, [], '請先選擇機種');
        document.getElementById('report-search-result').classList.add('hidden');
        if (!year || !month) {
            this.setStatus('請先選擇年份與月份。', false);
            return;
        }

        modelSelect.disabled = true;
        this.setStatus('正在載入機種...', false);
        try {
            const query = new URLSearchParams({ year, month, report_type: reportType });
            const payload = await this.requestJson(`/api/reports/models?${query}`);
            if (requestId !== this.modelRequestId) return;
            this.populateSelect(modelSelect, payload.models, '選擇機種');
            this.setStatus(
                payload.models.length ? '已載入機種，請選擇機種。' : '此月份沒有機種資料。',
                false
            );
        } catch (error) {
            if (requestId !== this.modelRequestId) return;
            this.populateSelect(modelSelect, [], '無法載入機種');
            this.setStatus(`載入機種失敗：${error.message}`, true);
        }
    },

    async loadStations(year, month, modelName, reportType) {
        const requestId = ++this.stationRequestId;
        this.searchRequestId += 1;
        const stationSelect = document.getElementById('report-station-select');
        const searchButton = document.getElementById('btn-search-report');
        const result = document.getElementById('report-search-result');
        result.classList.add('hidden');
        searchButton.disabled = true;
        this.populateSelect(stationSelect, [], modelName ? '載入站別中...' : '請先選擇機種');
        if (!year || !month || !modelName) {
            this.setStatus('請先選擇年份、月份與機種。', false);
            return;
        }

        stationSelect.disabled = true;
        this.setStatus('正在載入站別...', false);
        try {
            const query = new URLSearchParams({
                year,
                month,
                model_name: modelName,
                report_type: reportType
            });
            const payload = await this.requestJson(
                `/api/reports/stations?${query}`
            );
            if (requestId !== this.stationRequestId) return;
            this.populateSelect(stationSelect, payload.stations, '選擇站別');
            this.setStatus(
                payload.stations.length ? '已載入站別，請選擇站別。' : '此機種沒有可用的站別。',
                false
            );
        } catch (error) {
            if (requestId !== this.stationRequestId) return;
            this.populateSelect(stationSelect, [], '無法載入站別');
            this.setStatus(`載入站別失敗：${error.message}`, true);
        }
    },

    selectStation(station) {
        this.searchRequestId += 1;
        const result = document.getElementById('report-search-result');
        result.classList.add('hidden');
        this.updateSearchButton();
        if (!station) {
            this.setStatus('請選擇站別。', false);
            return;
        }
        this.setStatus('站別已更新，輸入序號查找測試報告。', false);
    },

    renderReports(reports, reportType) {
        const result = document.getElementById('report-search-result');
        result.replaceChildren();
        result.classList.remove('hidden');

        const reportTypeLabel = reportType === 'failed_data' ? 'Failed Data' : 'Pass Data';
        const heading = document.createElement('h3');
        heading.className = 'text-sm font-bold text-slate-900 mb-3';
        heading.textContent = `${reportTypeLabel}：共找到 ${reports.length} 筆報告，按測試時間由早到晚排列`;
        result.appendChild(heading);

        reports.forEach((report, index) => {
            const card = document.createElement('article');
            card.className = 'mb-3 rounded-xl border border-slate-200 p-4';

            const reportHeading = document.createElement('h4');
            reportHeading.className = 'text-sm font-bold text-slate-900';
            reportHeading.textContent = `${index + 1}. ${report.tested_at || '未提供測試時間'} | ${report.result || '未知結果'}`;
            card.appendChild(reportHeading);

            const identity = document.createElement('p');
            identity.className = 'mt-1 text-xs text-slate-500';
            identity.textContent = `${report.model_name || '未知機種'} / ${report.station_folder || report.station || '未知站別'} / ${report.serial_no || '未知序號'}`;
            card.appendChild(identity);

            const fields = [
                ['測試時間', report.tested_at],
                ['測試結果', report.result],
                ['測試程式', report.test_program],
                ['線別', report.line],
                ['測試組別', report.station_group],
                ['測試站別', report.station]
            ];
            const details = document.createElement('dl');
            details.className = 'mt-3 grid grid-cols-1 sm:grid-cols-2 gap-2';
            fields.forEach(([label, value]) => {
                const item = document.createElement('div');
                item.className = 'rounded-lg border border-slate-200 p-3';
                const term = document.createElement('dt');
                term.className = 'text-[11px] text-slate-500';
                term.textContent = label;
                const description = document.createElement('dd');
                description.className = 'mt-1 text-xs font-semibold text-slate-800 break-words';
                description.textContent = value || '無資料';
                item.append(term, description);
                details.appendChild(item);
            });
            card.appendChild(details);

            const failItems = Array.isArray(report.fail_items) ? report.fail_items : [];
            const failures = document.createElement('div');
            failures.className = 'mt-3 rounded-lg border border-rose-200 bg-rose-50 p-3';
            const failureHeading = document.createElement('h5');
            failureHeading.className = 'text-xs font-bold text-rose-800';
            failureHeading.textContent = '失敗測項';
            failures.appendChild(failureHeading);
            const failureList = document.createElement('ul');
            failureList.className = 'mt-2 space-y-1 text-xs text-rose-700';
            if (failItems.length) {
                failItems.forEach(item => {
                    const entry = document.createElement('li');
                    const step = item.step ?? item.sequence;
                    entry.textContent = `${step !== null && step !== undefined ? `Step ${step}: ` : ''}${item.description || '未提供描述'}`;
                    failureList.appendChild(entry);
                });
            } else {
                const entry = document.createElement('li');
                entry.textContent = '沒有記錄失敗測項';
                failureList.appendChild(entry);
            }
            failures.appendChild(failureList);
            card.appendChild(failures);
            result.appendChild(card);
        });
    },

    async search(year, month, modelName, station, serialNo, reportType) {
        const requestId = ++this.searchRequestId;
        const result = document.getElementById('report-search-result');
        result.classList.add('hidden');
        this.setStatus('正在查找報告...', false);
        try {
            const query = new URLSearchParams({
                year,
                month,
                report_type: reportType,
                model_name: modelName,
                station,
                serial_no: serialNo
            });
            const payload = await this.requestJson(`/api/reports/search?${query}`);
            if (requestId !== this.searchRequestId) return;
            this.renderReports(payload.reports, reportType);
            this.setStatus(`已找到 ${payload.reports.length} 筆測試報告。`, false);
        } catch (error) {
            if (requestId !== this.searchRequestId) return;
            this.setStatus(`查找報告失敗：${error.message}`, true);
        }
    },

    init() {
        const reportTypeSelect = document.getElementById('report-type-select');
        const yearSelect = document.getElementById('report-year-select');
        const monthSelect = document.getElementById('report-month-select');
        const modelSelect = document.getElementById('report-model-select');
        const stationSelect = document.getElementById('report-station-select');
        const serialInput = document.getElementById('report-serial-input');

        yearSelect.addEventListener('change', () => this.loadMonths(yearSelect.value));
        reportTypeSelect.addEventListener('change', () => {
            this.loadModels(yearSelect.value, monthSelect.value, reportTypeSelect.value);
        });
        monthSelect.addEventListener('change', () => {
            this.loadModels(yearSelect.value, monthSelect.value, reportTypeSelect.value);
        });
        modelSelect.addEventListener('change', () => {
            this.loadStations(
                yearSelect.value,
                monthSelect.value,
                modelSelect.value,
                reportTypeSelect.value
            );
        });
        stationSelect.addEventListener('change', () => this.selectStation(stationSelect.value));
        serialInput.addEventListener('input', () => this.updateSearchButton());
        document.getElementById('report-search-form').addEventListener('submit', event => {
            event.preventDefault();
            if (
                yearSelect.value
                && monthSelect.value
                && reportTypeSelect.value
                && modelSelect.value
                && stationSelect.value
                && serialInput.value.trim()
            ) {
                this.search(
                    yearSelect.value,
                    monthSelect.value,
                    modelSelect.value,
                    stationSelect.value,
                    serialInput.value.trim(),
                    reportTypeSelect.value
                );
            }
        });
        this.loadYears();
    }
};
