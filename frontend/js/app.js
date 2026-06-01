// Vue应用主逻辑
const app = Vue.createApp({
    data() {
        return {
            projects: [],
            currentProject: null,
            isDragging: false,
            stepStatus: {
                loading: true,
                available: false,
                mode: ''
            },
            catiaStatus: {
                loading: true,
                connected: false,
                serviceUrl: '',
                error: ''
            },
            catiaExtracting: false,
            editingName: false,
            editNameValue: '',
            showConfig: false,
            config: {
                dashscopeKey: '',
                items: []
            },
            materialImporting: false,
            clearMaterialsBeforeImport: true,
            materialList: [],
            // 上传状态
            uploadProgress: 0,
            isUploading: false,
            uploadStep: '',
            uploadMessage: '',
            uploadTotal: 100,
            progressTimer: null,
            // 提取状态
            extracting: false,
            extractProgress: 0,
            // 导入状态
            importProgress: 0,
            isImporting: false,
        };
    },
    
    mounted() {
        this.loadProjects();
        this.checkStatus();
        this.loadConfigs();
    },
    
    methods: {
        // 工具方法：检查项目是否有特定类型文件
        hasFileType(project, type) {
            if (!project || !project.parts) return false;
            return project.parts.some(p => p.file_type === type);
        },
        
        // 项目管理
        async loadProjects() {
            try {
                this.projects = await api.getProjects();
            } catch (e) {
                console.error('加载项目失败', e);
            }
        },
        
        async createProject() {
            const name = prompt('请输入项目名称:');
            if (!name) return;
            
            try {
                const project = await api.createProject(name);
                this.projects.push(project);
                this.selectProject(project.id);
            } catch (e) {
                alert('创建项目失败');
            }
        },
        
        async selectProject(projectId) {
            try {
                this.currentProject = await api.getProject(projectId);
                // 加载项目后，为所有已有材料的零件查询价格和密度
                if (this.currentProject && this.currentProject.parts) {
                    for (const part of this.currentProject.parts) {
                        if (part.material) {
                            await this.getMaterialPrice(part);
                        }
                    }
                }
            } catch (e) {
                alert('加载项目失败');
            }
        },
        
        async deleteProject(id) {
            if (!confirm('确定删除此项目?')) return;
            
            try {
                await api.deleteProject(id);
                this.projects = this.projects.filter(p => p.id !== id);
                if (this.currentProject && this.currentProject.id === id) {
                    this.currentProject = null;
                }
            } catch (e) {
                alert('删除失败');
            }
        },
        
        // 一键清空所有项目列表
        async clearAllProjects() {
            console.log('clearAllProjects 被调用');
            
            if (this.projects.length === 0) {
                alert('没有项目可清空');
                return;
            }
            
            if (!confirm(`确定要清空所有项目吗？\n此操作将删除 ${this.projects.length} 个项目，\n包括所有零件数据，此操作不可恢复！`)) {
                return;
            }
            
            console.log('开始删除项目，数量:', this.projects.length);
            
            try {
                // 逐个删除所有项目
                const projectsToDelete = [...this.projects];
                let deletedCount = 0;
                let failedCount = 0;
                
                for (const project of projectsToDelete) {
                    console.log('正在删除项目:', project.id, project.name);
                    try {
                        await api.deleteProject(project.id);
                        deletedCount++;
                    } catch (e) {
                        console.error('删除项目失败:', project.id, e);
                        failedCount++;
                    }
                }
                
                // 更新本地数据
                this.projects = [];
                this.currentProject = null;
                
                console.log('删除完成，成功:', deletedCount, '失败:', failedCount);
                
                if (failedCount > 0) {
                    alert(`清空完成！成功删除 ${deletedCount} 个项目，${failedCount} 个失败`);
                } else {
                    alert(`所有项目已清空（共 ${deletedCount} 个）`);
                }
            } catch (e) {
                console.error('清空失败', e);
                alert('清空失败: ' + (e.message || '未知错误'));
            }
        },
        
        // 文件上传
        async handleFileUpload(event) {
            console.log('handleFileUpload被调用', event);
            
            // 兼容拖拽和点击上传两种方式
            let files;
            if (event.dataTransfer && event.dataTransfer.files) {
                // 拖拽上传
                files = event.dataTransfer.files;
                console.log('拖拽模式，获取到文件:', files.length);
            } else if (event.target && event.target.files) {
                // 点击上传
                files = event.target.files;
                console.log('点击模式，获取到文件:', files.length);
            } else if (event.files) {
                // 直接传入files
                files = event.files;
                console.log('直接传入模式，获取到文件:', files.length);
            } else {
                console.error('无法获取文件', event);
                alert('无法获取文件，请重试');
                return;
            }
            
            console.log('文件类型:', typeof files, 'FileList:', files.constructor.name);
            
            if (!files || !files.length) {
                alert('未选择文件');
                return;
            }
            
            if (!this.currentProject) {
                alert('请先创建或选择一个项目');
                return;
            }
            
            // 检查文件名有效性
            const invalidFiles = [];
            for (let i = 0; i < files.length; i++) {
                const filename = files[i].name;
                // 检查是否包含可能导致问题的字符
                if (/[<>:"/\\|?*\x00-\x1f]/.test(filename)) {
                    invalidFiles.push(filename);
                }
            }
            
            if (invalidFiles.length > 0) {
                alert(`以下文件名包含特殊字符，无法上传：\n${invalidFiles.join('\n')}\n\n请重命名文件后再试！`);
                return;
            }
            
            console.log('开始上传，projectId:', this.currentProject.id, '文件数:', files.length);
            
            this.isUploading = true;
            this.uploadProgress = 0;
            this.uploadStep = 'upload';
            this.uploadMessage = '正在上传文件...';
            this.uploadTotal = 100;
            
            // 清除之前的定时器
            if (this.progressTimer) {
                clearInterval(this.progressTimer);
                this.progressTimer = null;
            }
            
            // 启动进度轮询 - 用于监控后端处理进度
            this.progressTimer = setInterval(async () => {
                try {
                    const progress = await api.getUploadProgress(this.currentProject.id);
                    this.uploadStep = progress.step || '';
                    this.uploadMessage = progress.message || '';
                    this.uploadProgress = progress.progress || 0;
                    this.uploadTotal = progress.total || 100;
                } catch (e) {
                    console.error('获取进度失败', e);
                }
            }, 500);
            
            try {
                // 调用上传API
                this.uploadMessage = '上传中，请稍候...';
                const result = await api.uploadFiles(this.currentProject.id, Array.from(files));
                
                // 上传API返回后，等待一小段时间让用户看到进度
                await new Promise(resolve => setTimeout(resolve, 800));
                
                // 显示完成状态
                this.uploadStep = 'complete';
                this.uploadProgress = 100;
                this.uploadMessage = '处理完成！';
                
                // 再等待一小段时间让用户看到完成状态
                await new Promise(resolve => setTimeout(resolve, 1200));
                
                // 使用返回的数据更新项目
                if (result && result.parts) {
                    this.currentProject = result;
                    console.log('项目数据已更新:', result);
                } else {
                    await this.selectProject(this.currentProject.id);
                }
                
                // 显示成功提示
                alert('上传成功！共处理 ' + files.length + ' 个文件，识别 ' + (result.parts?.length || 0) + ' 个零件');
            } catch (e) {
                console.error('上传错误', e);
                console.error('错误详情:', e);
                console.error('错误类型:', e.name);
                console.error('错误消息:', e.message);
                console.error('响应数据:', e.response?.data);
                let errorMsg = '未知错误';
                
                // 检查是否是浏览器端的访问拒绝错误 (ERR_ACCESS_DENIED)
                const isAccessError = e.message?.includes('Access') || 
                                      e.name === 'SecurityError' ||
                                      e.message?.includes('DENIED') ||
                                      e.message?.includes('denied') ||
                                      e.message?.includes('Permission');
                
                if (isAccessError) {
                    errorMsg = '⚠️ 文件访问被拒绝！\n\n可能的原因：\n1. 文件正在被其他程序占用\n   → 请关闭 CAD 软件（SolidWorks/CATIA/ProE 等）\n2. 文件名包含特殊字符\n   → 请重命名为纯英文/数字名称\n3. 杀毒软件拦截\n   → 请检查杀毒软件设置\n4. 文件权限不足\n   → 尝试以管理员身份运行浏览器';
                } else if (e.response) {
                    // 服务器返回错误
                    errorMsg = e.response.data?.detail || e.response.statusText || `HTTP ${e.response.status}`;
                    if (e.response.data?.error) {
                        errorMsg += ' - ' + e.response.data.error;
                    }
                    if (e.uploadBatch && e.uploadBatchCount) {
                        errorMsg = `第 ${e.uploadBatch}/${e.uploadBatchCount} 批上传失败: ` + errorMsg;
                    }
                } else if (e.message?.includes('Failed to fetch') || e.message?.includes('Load failed')) {
                    errorMsg = '网络错误: 上传请求未成功发出或被中途断开，请先刷新页面后重试；如果仍失败，请检查文件是否过大或目录内是否包含异常文件';
                } else if (e.request) {
                    // 请求发出但没有收到响应（网络问题）
                    errorMsg = '网络错误: 服务器无响应，请检查后端服务是否启动';
                } else {
                    errorMsg = e.message || '未知错误';
                }
                alert('上传失败: ' + errorMsg);
            } finally {
                // 清除进度轮询
                if (this.progressTimer) {
                    clearInterval(this.progressTimer);
                    this.progressTimer = null;
                }
                
                // 延迟清除UI状态，让用户看到最终结果
                setTimeout(() => {
                    this.isUploading = false;
                    this.uploadProgress = 0;
                    this.uploadStep = '';
                    this.uploadMessage = '';
                    // 重置文件输入
                    if (event.target) {
                        event.target.value = '';
                    }
                }, 500);
            }
        },
        
        // 提取功能
        async extractWithStep() {
            if (!this.currentProject) return;
            
            this.extracting = true;
            this.extractProgress = 0;
            
            try {
                await api.extractWithStep(this.currentProject.id);
                await this.selectProject(this.currentProject.id);
                alert('STEP提取完成');
            } catch (e) {
                alert('提取失败: ' + e.response?.data?.detail || '未知错误');
            } finally {
                this.extracting = false;
                this.extractProgress = 0;
            }
        },
        
        async extractWithCatia() {
            if (!this.currentProject) return;
            
            this.catiaExtracting = true;
            
            try {
                await api.extractWithCatia(this.currentProject.id);
                await this.selectProject(this.currentProject.id);
                alert('CATIA提取完成');
            } catch (e) {
                alert('提取失败: ' + e.response?.data?.detail || '未知错误');
            } finally {
                this.catiaExtracting = false;
            }
        },
        
        async extractWithPdf() {
            if (!this.currentProject) return;
            
            this.extracting = true;
            this.extractProgress = 0;
            
            try {
                await api.extractWithPdf(this.currentProject.id);
                await this.selectProject(this.currentProject.id);
                alert('PDF提取完成');
            } catch (e) {
                alert('提取失败: ' + e.response?.data?.detail || '未知错误');
            } finally {
                this.extracting = false;
                this.extractProgress = 0;
            }
        },
        

        
        // 材料价格和密度
        async getMaterialPrice(part) {
            if (!part.material) {
                part.unit_price = null;
                part.material_density = null;
                this.recalculatePartCost(part);
                return;
            }
            
            try {
                const res = await api.getMaterialPrice(part.material);
                if (res && res.price) {
                    part.unit_price = res.price;
                    // 保存密度信息（g/cm³）
                    if (res.density) {
                        part.material_density = res.density;
                    } else {
                        part.material_density = null;
                    }
                } else {
                    part.unit_price = null;
                    part.material_density = null;
                }
                this.recalculatePartCost(part);
            } catch (e) {
                console.error('获取材料价格失败', e);
                part.unit_price = null;
                part.material_density = null;
                this.recalculatePartCost(part);
            }
        },

        // 打开材料价格库弹窗
        async openMaterialLib() {
            this.showConfig = false;
            this.materialImporting = true;
            await this.loadMaterialList();
        },
        
        async importMaterials(event) {
            const file = event.target.files[0];
            if (!file) return;
            
            this.materialImporting = true;
            await this.loadMaterialList();
            
            try {
                await api.importMaterials(file);
                alert('材料价格导入成功');
                await this.loadMaterialList();
            } catch (e) {
                alert('导入失败: ' + e.response?.data?.detail || '未知错误');
            } finally {
                event.target.value = '';
            }
        },
        
        // 加载材料列表
        async loadMaterialList() {
            try {
                const data = await api.listMaterials();
                this.materialList = data.materials || data || [];
            } catch (e) {
                console.error('加载材料列表失败', e);
            }
        },
        
        // 成本计算 - 并自动保存到后端
        async recalculatePartCost(part) {
            if (part.is_assembly) return;
            
            const unitPrice = part.unit_price || 0;
            const weight = part.weight || 0;
            const area = part.area || 0;
            
            part.material_cost = unitPrice * weight;
            part.surface_cost = 0; // 表面处理成本计算逻辑
            part.machining_cost = 0; // 加工成本计算逻辑
            part.total_cost = part.material_cost + part.surface_cost + part.machining_cost;
            
            this.updateProjectCost();
            
            // 自动保存到后端
            if (this.currentProject && this.currentProject.id) {
                try {
                    await api.updateParts(this.currentProject.id, this.currentProject.parts);
                    console.log('零件成本已自动保存');
                } catch (e) {
                    console.error('保存零件成本失败', e);
                }
            }
        },
        
        // 自动计算成本 - 并保存到后端
        async autoCalculateCost(part) {
            if (part.is_assembly) return;
            
            const unitPrice = part.unit_price || 0;
            const weight = part.weight || 0;
            
            if (unitPrice > 0 && weight > 0) {
                part.total_cost = unitPrice * weight;
                this.updateProjectCost();
                
                // 保存到后端
                if (this.currentProject && this.currentProject.id) {
                    try {
                        await api.updateParts(this.currentProject.id, this.currentProject.parts);
                        alert('成本计算完成并已保存！');
                    } catch (e) {
                        console.error('保存失败', e);
                        alert('成本计算完成，保存失败');
                    }
                } else {
                    alert('成本计算完成！');
                }
            } else {
                alert('请先填写单价和重量');
            }
        },
        
        updateProjectCost() {
            if (!this.currentProject) return;
            
            let total = 0;
            this.currentProject.parts.forEach(part => {
                if (!part.is_assembly && part.total_cost) {
                    total += part.total_cost * part.quantity;
                }
            });
            this.currentProject.total_cost = total;
        },
        
        // 导出功能
        async exportExcel() {
            if (!this.currentProject) return;
            
            try {
                const blob = await api.exportExcel(this.currentProject.id);
                const url = window.URL.createObjectURL(new Blob([blob]));
                const link = document.createElement('a');
                link.href = url;
                link.download = `${this.currentProject.name}_BOM清单.xlsx`;
                link.click();
                window.URL.revokeObjectURL(url);
            } catch (e) {
                alert('导出失败');
            }
        },
        
        // 服务状态
        async checkStatus() {
            await Promise.all([
                this.checkStepStatus(),
                this.checkCatiaStatus()
            ]);
        },
        
        async checkStepStatus() {
            this.stepStatus.loading = true;
            try {
                const res = await api.checkStepStatus();
                this.stepStatus = {
                    loading: false,
                    available: res.available,
                    mode: res.mode || ''
                };
            } catch (e) {
                this.stepStatus = {
                    loading: false,
                    available: false,
                    mode: ''
                };
            }
        },
        
        async checkCatiaStatus() {
            this.catiaStatus.loading = true;
            try {
                const res = await api.checkCatiaStatus();
                this.catiaStatus = {
                    loading: false,
                    connected: res.status === 'ok' && res.catia_connected,
                    serviceUrl: res.service_url || '',
                    error: res.error || ''
                };
            } catch (e) {
                this.catiaStatus = {
                    loading: false,
                    connected: false,
                    serviceUrl: '',
                    error: 'Cannot reach CATIA service'
                };
            }
        },
        
        // 配置管理
        async loadConfigs() {
            try {
                const configs = await api.getConfigs();
                this.config.items = configs;
                const dashscopeKey = configs.find(c => c.key === 'dashscope_api_key');
                if (dashscopeKey) {
                    this.config.dashscopeKey = dashscopeKey.value;
                }
            } catch (e) {
                console.error('加载配置失败', e);
            }
        },
        
        async saveConfig() {
            try {
                await api.updateConfig('dashscope_api_key', this.config.dashscopeKey);
                alert('配置保存成功');
                this.showConfig = false;
            } catch (e) {
                alert('保存失败');
            }
        },
        
        // 辅助方法
        formatDate(dateStr) {
            if (!dateStr) return '';
            const date = new Date(dateStr);
            return date.toLocaleString('zh-CN');
        },
        
        // 一键清空所有列表
        async clearAllLists() {
            if (!this.currentProject) {
                alert('请先选择一个项目');
                return;
            }
            
            if (this.currentProject.parts.length === 0) {
                alert('当前项目没有零件可清空');
                return;
            }
            
            if (!confirm(`确定要清空 "${this.currentProject.name}" 的所有零件清单吗？\n此操作不可恢复！`)) {
                return;
            }
            
            try {
                // 调用API清空零件列表
                await api.updateParts(this.currentProject.id, []);
                this.currentProject.parts = [];
                this.currentProject.total_cost = 0;
                alert('零件清单已全部清空');
            } catch (e) {
                console.error('清空失败', e);
                alert('清空失败: ' + (e.response?.data?.detail || '未知错误'));
            }
        },
        
        startEditName() {
            this.editNameValue = this.currentProject.name;
            this.editingName = true;
        },
        
        async saveName() {
            if (!this.editNameValue) return;
            
            try {
                await api.updateProject(this.currentProject.id, { name: this.editNameValue });
                this.currentProject.name = this.editNameValue;
                this.editingName = false;
            } catch (e) {
                alert('保存失败');
            }
        },
        
        cancelEditName() {
            this.editingName = false;
        },
        
        // 拖放功能
        onDragEnter(event) {
            event.preventDefault();
            event.stopPropagation();
            console.log('dragenter 触发');
            this.isDragging = true;
        },
        
        onDragOver(event) {
            event.preventDefault();
            event.stopPropagation();
            event.dataTransfer.dropEffect = 'copy';
            if (!this.isDragging) {
                console.log('dragover 触发，设为true');
                this.isDragging = true;
            }
        },
        
        onDragLeave(event) {
            event.preventDefault();
            event.stopPropagation();
            // 只有真正离开区域时才重置
            const relatedTarget = event.relatedTarget;
            const currentTarget = event.currentTarget;
            if (!relatedTarget || !currentTarget.contains(relatedTarget)) {
                console.log('真正离开区域，重置isDragging');
                this.isDragging = false;
            }
        },
        
        onDrop(event) {
            event.preventDefault();
            event.stopPropagation();
            this.isDragging = false;
            const files = event.dataTransfer.files;
            console.log('拖拽文件:', files.length, '个文件');
            
            if (!this.currentProject) {
                alert('请先选择一个项目');
                return;
            }
            
            if (files && files.length > 0) {
                console.log('调用handleFileUpload，projectId:', this.currentProject.id);
                this.handleFileUpload({ files: files });
            } else {
                alert('未检测到文件，请重新拖拽');
            }
        },
        
        // 材料价格导入
        async importMaterials(event) {
            const file = event.target.files[0];
            if (!file) return;
            
            this.importProgress = 0;
            this.isImporting = true;
            
            // 监听导入进度事件
            const handleProgress = (e) => {
                this.importProgress = e.detail;
            };
            
            window.addEventListener('importProgress', handleProgress);
            
            try {
                const result = await api.importMaterials(file, this.clearMaterialsBeforeImport);
                // 确保进度显示为100%后再提示成功
                this.importProgress = 100;
                // 延迟一点时间，让用户看到100%的进度
                await new Promise(resolve => setTimeout(resolve, 500));
                alert(result.message || '导入成功');
                this.materialImporting = false;
                await this.loadMaterialList();
            } catch (e) {
                alert('导入失败: ' + (e.response?.data?.error || e.message));
            } finally {
                this.importProgress = 0;
                this.isImporting = false;
                // 移除事件监听器
                window.removeEventListener('importProgress', handleProgress);
            }
        }
    }
});

// 挂载应用
app.mount('#app');
