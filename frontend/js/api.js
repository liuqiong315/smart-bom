// API基础配置
const API_BASE = window.location.origin;

async function parseJsonResponse(response) {
    const text = await response.text();
    if (!text) {
        return null;
    }
    try {
        return JSON.parse(text);
    } catch (error) {
        return text;
    }
}

function chunkFiles(files, chunkSize = 20) {
    const chunks = [];
    for (let i = 0; i < files.length; i += chunkSize) {
        chunks.push(files.slice(i, i + chunkSize));
    }
    return chunks;
}

const SUPPORTED_UPLOAD_EXTENSIONS = new Set([
    '.pdf',
    '.step',
    '.stp',
    '.catpart',
    '.catproduct',
    '.sldprt',
    '.sldasm',
    '.iges',
    '.igs',
    '.x_t',
    '.x_b',
    '.prt',
    '.asm',
    '.sat',
    '.iam',
    '.ipt',
    '.zip'
]);

function getFileExtension(filename) {
    const lowerName = (filename || '').toLowerCase();
    const dotIndex = lowerName.lastIndexOf('.');
    return dotIndex >= 0 ? lowerName.slice(dotIndex) : '';
}

function sanitizeUploadName(filename, fallback) {
    const cleanName = (filename || fallback || '')
        .replace(/[<>:"/\\|?*\x00-\x1f]/g, '_')
        .trim();
    return cleanName || fallback;
}

async function cloneForUpload(file, fallbackName) {
    const safeName = sanitizeUploadName(file.name, fallbackName);
    const buffer = await file.arrayBuffer();
    return new File([buffer], safeName, {
        type: file.type || 'application/octet-stream',
        lastModified: file.lastModified || Date.now(),
    });
}

// API调用函数
const api = {
    // 项目管理
    async createProject(name) {
        const response = await axios.post(`${API_BASE}/api/projects`, { name });
        return response.data;
    },
    
    async getProjects() {
        const response = await axios.get(`${API_BASE}/api/projects`);
        return response.data;
    },
    
    async getProject(projectId) {
        const response = await axios.get(`${API_BASE}/api/projects/${projectId}`);
        return response.data;
    },
    
    async updateProject(projectId, projectData) {
        const response = await axios.put(`${API_BASE}/api/projects/${projectId}`, projectData);
        return response.data;
    },
    
    async deleteProject(projectId) {
        const response = await axios.delete(`${API_BASE}/api/projects/${projectId}`);
        return response.data;
    },
    
    // 文件上传
    async uploadFiles(projectId, files) {
        const visibleFiles = files.filter(file => {
            const relativePath = file.webkitRelativePath || file.name || '';
            const pathSegments = relativePath.split('/').filter(Boolean);
            const hasHiddenSegment = pathSegments.some(segment => segment.startsWith('.'));
            const isMacMetadata = relativePath.includes('__MACOSX') || file.name === '.DS_Store';
            const extension = getFileExtension(file.name);
            return !hasHiddenSegment && !isMacMetadata && SUPPORTED_UPLOAD_EXTENSIONS.has(extension);
        }).sort((a, b) => (a.size || 0) - (b.size || 0));

        if (!visibleFiles.length) {
            throw new Error('未找到可上传的有效文件，请确认文件夹内包含 PDF、STEP、CATIA、SolidWorks 或 ZIP 文件');
        }

        const batches = chunkFiles(visibleFiles, 1);
        let lastResult = null;

        for (let index = 0; index < batches.length; index += 1) {
            const batch = batches[index];
            const formData = new FormData();
            for (let fileIndex = 0; fileIndex < batch.length; fileIndex += 1) {
                const file = batch[fileIndex];
                try {
                    const uploadFile = await cloneForUpload(file, `file_${index + 1}_${fileIndex + 1}`);
                    formData.append('files', uploadFile);
                } catch (error) {
                    const readError = new Error(`读取文件失败: ${file.name}`);
                    readError.cause = error;
                    readError.uploadFileName = file.name;
                    throw readError;
                }
            }

            const baseProgress = Math.round((index / batches.length) * 100);
            window.dispatchEvent(new CustomEvent('uploadProgress', { detail: Math.max(baseProgress, 5) }));

            const response = await fetch(`${API_BASE}/api/projects/${projectId}/upload`, {
                method: 'POST',
                body: formData
            });

            const data = await parseJsonResponse(response);
            if (!response.ok) {
                const error = new Error(
                    data?.detail || data?.error || response.statusText || `HTTP ${response.status}`
                );
                error.response = {
                    status: response.status,
                    statusText: response.statusText,
                    data: typeof data === 'object' && data !== null ? data : { detail: data }
                };
                error.uploadBatch = index + 1;
                error.uploadBatchCount = batches.length;
                error.uploadFileName = batch.map(file => file.name).join(', ');
                throw error;
            }

            lastResult = data;
            const percent = Math.round(((index + 1) / batches.length) * 100);
            window.dispatchEvent(new CustomEvent('uploadProgress', { detail: percent }));
        }

        return lastResult;
    },
    
    // 获取上传进度
    async getUploadProgress(projectId) {
        const response = await axios.get(`${API_BASE}/api/projects/${projectId}/progress`);
        return response.data;
    },
    
    // 提取功能
    async extractWithStep(projectId) {
        const response = await axios.post(`${API_BASE}/api/projects/${projectId}/step-extract`);
        return response.data;
    },
    
    async extractWithCatia(projectId) {
        const response = await axios.post(`${API_BASE}/api/projects/${projectId}/catia-extract`);
        return response.data;
    },
    
    async extractWithPdf(projectId) {
        const response = await axios.post(`${API_BASE}/api/projects/${projectId}/pdf-extract`);
        return response.data;
    },
    
    // 材料和价格
    async getMaterialPrice(material) {
        const response = await axios.get(`${API_BASE}/api/materials/price`, { params: { name: material } });
        return response.data;
    },
    
    async importMaterials(file, clear = false) {
        const formData = new FormData();
        formData.append('file', file);
        if (clear) {
            formData.append('clear', 'true');
        }

        window.dispatchEvent(new CustomEvent('importProgress', { detail: 5 }));

        const response = await fetch(`${API_BASE}/api/import-materials`, {
            method: 'POST',
            body: formData
        });

        const data = await parseJsonResponse(response);
        if (!response.ok) {
            const error = new Error(
                data?.detail || data?.error || response.statusText || `HTTP ${response.status}`
            );
            error.response = {
                status: response.status,
                statusText: response.statusText,
                data: typeof data === 'object' && data !== null ? data : { detail: data }
            };
            throw error;
        }

        window.dispatchEvent(new CustomEvent('importProgress', { detail: 100 }));
        return data;
    },
    
    async listMaterials() {
        const response = await axios.get(`${API_BASE}/api/materials`);
        return response.data;
    },
    

    
    // 导出功能
    async exportExcel(projectId) {
        const response = await axios.get(`${API_BASE}/api/projects/${projectId}/export?format=excel`, {
            responseType: 'blob'
        });
        return response.data;
    },
    
    // 服务状态
    async checkStepStatus() {
        const response = await axios.get(`${API_BASE}/api/step/status`);
        return response.data;
    },
    
    async checkCatiaStatus() {
        const response = await axios.get(`${API_BASE}/api/catia/status`);
        return response.data;
    },
    
    // 配置管理
    async getConfigs() {
        const response = await axios.get(`${API_BASE}/api/configs`);
        return response.data;
    },
    
    async updateConfig(key, value) {
        const response = await axios.post(`${API_BASE}/api/configs`, { key, value });
        return response.data;
    },
    
    // 零件管理
    async updateParts(projectId, parts) {
        const response = await axios.put(`${API_BASE}/api/projects/${projectId}/parts`, { parts });
        return response.data;
    },
    
    // 计算项目成本
    async calculateProjectCosts(projectId) {
        const response = await axios.post(`${API_BASE}/api/projects/${projectId}/calculate`);
        return response.data;
    }
};
