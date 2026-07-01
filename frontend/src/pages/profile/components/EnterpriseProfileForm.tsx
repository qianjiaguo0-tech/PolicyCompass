import type { ReactNode } from 'react';
import { Building2, Coins, ShieldCheck, AlertCircle, Users, Award, Briefcase, Zap } from 'lucide-react';
import type { ProfileEditorData } from '../../../services/profileService';

type SectionValue = Record<string, unknown>;

type EnterpriseProfileFormProps = {
    editor?: ProfileEditorData | null;
};

type SelectOption = string | { value: string; label: string };

const inputClass =
    'w-full bg-adaptive-bg border border-adaptive-border rounded-lg px-3 py-2 text-sm text-adaptive-text focus:outline-none focus:border-brand-tech focus:ring-1 focus:ring-brand-tech transition-all';
const whiteInputClass =
    'w-full bg-white border border-adaptive-border rounded-lg px-3 py-2 text-sm text-adaptive-text focus:outline-none focus:border-brand-tech focus:ring-1 focus:ring-brand-tech transition-all';
const warningInputClass =
    'w-full bg-adaptive-bg border border-warning/50 rounded-lg px-3 py-2 text-sm text-adaptive-text focus:outline-none focus:border-warning focus:ring-1 focus:ring-warning transition-all placeholder:text-adaptive-text-muted';

const sectionFromEditor = (editor: ProfileEditorData | null | undefined, key: string): SectionValue => {
    const raw = editor?.sections.find((section) => section.key === key)?.value;
    if (!raw) return {};
    try {
        const parsed = JSON.parse(raw);
        if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
            return parsed as SectionValue;
        }
    } catch {
        return {};
    }
    return {};
};

const hasValue = (value: unknown): boolean => {
    if (value === null || value === undefined) return false;
    if (typeof value === 'string') return value.trim().length > 0;
    if (Array.isArray(value)) return value.length > 0;
    if (typeof value === 'object') return Object.keys(value as SectionValue).length > 0;
    return true;
};

const toText = (value: unknown): string => {
    if (!hasValue(value)) return '';
    if (Array.isArray(value)) return value.map(String).join('、');
    if (typeof value === 'object') return JSON.stringify(value);
    return String(value);
};

const firstText = (section: SectionValue, keys: string[], fallback = ''): string => {
    for (const key of keys) {
        if (hasValue(section[key])) return toText(section[key]);
    }
    return fallback;
};

const optionValue = (option: SelectOption): string => (typeof option === 'string' ? option : option.value);
const optionLabel = (option: SelectOption): string => (typeof option === 'string' ? option : option.label);

const selectedValue = (value: string, options: SelectOption[]): string => {
    if (!value) return '';
    if (options.some((option) => optionValue(option) === value)) return value;
    return value;
};

const normalizeOpcValue = (raw: string): string => {
    if (raw === 'yes' || raw === 'no') return raw;
    if (raw.includes('是')) return 'yes';
    if (raw.includes('否')) return 'no';
    return '';
};

const arrayText = (section: SectionValue, key: string): string[] => {
    const value = section[key];
    if (Array.isArray(value)) return value.map(String);
    if (typeof value === 'string' && value.trim()) return value.split(/[、,，]/).map((item) => item.trim()).filter(Boolean);
    return [];
};

function Field({
    label,
    children,
    className = '',
    warning = false,
    icon,
}: {
    label: string;
    children: ReactNode;
    className?: string;
    warning?: boolean;
    icon?: ReactNode;
}) {
    return (
        <div className={className}>
            <label className={`block text-xs font-bold mb-1.5 pl-1 ${warning ? 'text-warning flex items-center gap-1' : 'text-adaptive-text-muted'}`}>
                {icon}
                {label}
            </label>
            {children}
        </div>
    );
}

function TextInput({
    label,
    value,
    type = 'text',
    placeholder,
    disabled = false,
    warning = false,
    className = '',
    inputClassName = inputClass,
    icon,
}: {
    label: string;
    value: string;
    type?: string;
    placeholder?: string;
    disabled?: boolean;
    warning?: boolean;
    className?: string;
    inputClassName?: string;
    icon?: ReactNode;
}) {
    const disabledClass = disabled
        ? 'w-full bg-adaptive-panel border border-adaptive-border border-dashed rounded-lg px-3 py-2 text-sm text-brand-tech font-bold cursor-not-allowed'
        : inputClassName;
    return (
        <Field label={label} className={className} warning={warning} icon={icon}>
            <input
                type={type}
                defaultValue={value}
                disabled={disabled}
                placeholder={placeholder}
                className={disabledClass}
            />
        </Field>
    );
}

function TextAreaInput({
    label,
    value,
    placeholder,
}: {
    label: string;
    value: string;
    placeholder?: string;
}) {
    return (
        <Field label={label}>
            <textarea
                defaultValue={value}
                placeholder={placeholder}
                rows={3}
                className="w-full bg-adaptive-bg border border-adaptive-border rounded-lg px-3 py-2 text-sm text-adaptive-text focus:outline-none focus:border-brand-tech focus:ring-1 focus:ring-brand-tech transition-all resize-y placeholder:text-adaptive-text-muted"
            />
        </Field>
    );
}

function SelectInput({
    label,
    value,
    options,
    className = '',
    selectClassName = inputClass,
    icon,
}: {
    label: string;
    value: string;
    options: SelectOption[];
    className?: string;
    selectClassName?: string;
    icon?: ReactNode;
}) {
    const normalized = selectedValue(value, options);
    const hasCustomValue = Boolean(normalized) && !options.some((option) => optionValue(option) === normalized);

    return (
        <Field label={label} className={className} icon={icon}>
            <select defaultValue={normalized} className={selectClassName}>
                <option value="">未填写</option>
                {hasCustomValue && <option value={normalized}>{normalized}</option>}
                {options.map((option) => (
                    <option key={optionValue(option)} value={optionValue(option)}>
                        {optionLabel(option)}
                    </option>
                ))}
            </select>
        </Field>
    );
}

export default function EnterpriseProfileForm({ editor }: EnterpriseProfileFormProps) {
    const basicInfo = sectionFromEditor(editor, 'basic_info');
    const operationData = sectionFromEditor(editor, 'operation_data');
    const certifications = sectionFromEditor(editor, 'certifications');
    const intellectualProperty = sectionFromEditor(editor, 'intellectual_property');
    const aiCompliance = sectionFromEditor(editor, 'ai_compliance');
    const opcInfo = sectionFromEditor(editor, 'opc_info');
    const policyHistory = sectionFromEditor(editor, 'policy_history');

    const enterpriseName = editor?.name || firstText(basicInfo, ['企业名称', '公司名称']);
    const creditCode = editor?.secondaryValue || firstText(basicInfo, ['统一社会信用代码']);
    const aiDirections = new Set([
        ...arrayText(opcInfo, 'AI技术方向'),
        ...['大模型/智能体', 'AI+工具/开发生态', 'AI内容创作 (AIGC)', 'AI+医疗/制造'].filter((item) => hasValue(opcInfo[item])),
    ]);

    return (
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-6 pt-4">
            <div className="space-y-6">
                <div className="bg-white border border-adaptive-border rounded-xl shadow-sm p-5 hover:shadow-md transition-shadow">
                    <h3 className="flex items-center gap-2 font-bold text-brand-deep border-b border-adaptive-border-light pb-3 mb-4">
                        <Building2 className="w-4 h-4 text-brand-tech" /> 基础架构与行业
                    </h3>
                    <div className="space-y-4">
                        <TextInput label="企业名称 *" value={enterpriseName} />
                        <TextInput label="统一社会信用代码 *" value={creditCode} />
                        <div className="grid grid-cols-2 gap-2">
                            <TextInput label="成立日期 *" type="date" value={firstText(basicInfo, ['成立日期', '注册日期'])} />
                            <TextInput label="注册资本(万) *" type="number" value={firstText(basicInfo, ['注册资本(万)', '注册资本（万）', '注册资本'])} />
                        </div>
                        <SelectInput
                            label="所属行业 *"
                            value={firstText(basicInfo, ['所属行业', '行业'])}
                            options={['软件和信息技术服务业', '人工智能硬件制造', '互联网平台服务']}
                        />
                        <TextInput
                            label="企业阶段 (系统自动计算)"
                            value={firstText(basicInfo, ['企业阶段 (系统自动计算)', '企业阶段'], '未填写')}
                            disabled
                        />
                    </div>
                </div>

                <div className="bg-white border border-adaptive-border rounded-xl shadow-sm p-5 hover:shadow-md transition-shadow">
                    <h3 className="flex items-center gap-2 font-bold text-brand-deep border-b border-adaptive-border-light pb-3 mb-4">
                        <Coins className="w-4 h-4 text-brand-tech" /> 经营与研发数据
                    </h3>
                    <div className="space-y-4">
                        <TextInput
                            label="上年度营收 (万元) *"
                            type="number"
                            value={firstText(operationData, ['上年度营收 (万元)', '上年度营收(万元)', '年营收(万元)', '年营收（万元）'])}
                            placeholder="必填"
                            warning
                            inputClassName={warningInputClass}
                            icon={<AlertCircle className="w-3 h-3" />}
                        />
                        <div className="grid grid-cols-2 gap-2">
                            <TextInput label="员工人数 *" type="number" value={firstText(operationData, ['员工人数', '员工规模'])} />
                            <TextInput label="研发人员数" type="number" value={firstText(operationData, ['研发人员数', '研发人员数量'])} />
                        </div>
                        <div className="grid grid-cols-2 gap-2">
                            <TextInput label="研发费用 (万元)" type="number" value={firstText(operationData, ['研发费用 (万元)', '研发费用(万元)'])} />
                            <TextInput label="研发投入占比 (%)" type="number" value={firstText(operationData, ['研发投入占比 (%)', '研发投入占比(%)', '研发人员占比(%)'])} />
                        </div>
                        <div className="grid grid-cols-2 gap-2">
                            <TextInput label="工业软件国产率(%)" type="number" value={firstText(operationData, ['工业软件国产率(%)', '工业软件国产率'])} />
                            <SelectInput
                                label="CMMM评估等级"
                                value={firstText(operationData, ['CMMM评估等级'])}
                                options={['无', '一级', '二级（规范级）', '三级（集成级）']}
                            />
                        </div>
                    </div>
                </div>
            </div>

            <div className="space-y-6">
                <div className="bg-white border border-adaptive-border rounded-xl shadow-sm p-5 hover:shadow-md transition-shadow">
                    <h3 className="flex items-center gap-2 font-bold text-brand-deep border-b border-adaptive-border-light pb-3 mb-4">
                        <Award className="w-4 h-4 text-brand-tech" /> 通用资质与知识产权
                    </h3>
                    <div className="space-y-4">
                        <div className="grid grid-cols-2 gap-2">
                            <SelectInput
                                label="高新技术企业"
                                value={firstText(certifications, ['高新技术企业'])}
                                options={['已认定', '未认定']}
                            />
                            <SelectInput
                                label="专精特新"
                                value={firstText(certifications, ['专精特新'])}
                                options={['省级专精特新', '国家小巨人', '无']}
                            />
                        </div>
                        <div className="grid grid-cols-2 gap-2">
                            <SelectInput
                                label="科小入库"
                                value={firstText(certifications, ['科小入库', '科技型中小企业'])}
                                options={['已入库', '未入库']}
                            />
                            <SelectInput
                                label="数据资产入表"
                                value={firstText(certifications, ['数据资产入表'])}
                                options={['未完成', '已完成评估', '已入表']}
                            />
                        </div>
                        <div className="grid grid-cols-2 gap-2">
                            <TextInput label="发明专利数" type="number" value={firstText(intellectualProperty, ['发明专利数'])} />
                            <TextInput label="软著数" type="number" value={firstText(intellectualProperty, ['软著数', '软件著作权数'])} />
                        </div>
                    </div>
                </div>

                <div className="bg-white border border-adaptive-border rounded-xl shadow-sm p-5 hover:shadow-md transition-shadow">
                    <h3 className="flex items-center gap-2 font-bold text-brand-deep border-b border-adaptive-border-light pb-3 mb-4">
                        <Award className="w-4 h-4 text-brand-tech" /> 企业成果与历史荣誉
                    </h3>
                    <div className="space-y-4">
                        <TextAreaInput
                            label="已获政策/补贴"
                            value={firstText(policyHistory, ['已获政策/补贴', '已获政策补贴'])}
                            placeholder="例如：2024年获得某专项资金补贴50万元"
                        />
                        <TextAreaInput
                            label="已获资质/荣誉"
                            value={firstText(policyHistory, ['已获资质/荣誉', '企业荣誉'])}
                            placeholder="例如：市级专精特新、创新创业大赛奖项等"
                        />
                        <TextAreaInput
                            label="项目成果/落地案例"
                            value={firstText(policyHistory, ['项目成果/落地案例', '项目成果', '落地案例'])}
                            placeholder="说明代表项目、应用场景、服务客户和实际效果"
                        />
                        <TextAreaInput
                            label="测试验证成果"
                            value={firstText(policyHistory, ['测试验证成果'])}
                            placeholder="例如：第三方测试报告、验收报告、上线证明"
                        />
                        <TextAreaInput
                            label="标准/奖项/媒体报道"
                            value={firstText(policyHistory, ['标准/奖项/媒体报道', '标准奖项媒体报道'])}
                            placeholder="例如：参与标准、获得奖项、公开报道链接或说明"
                        />
                        <TextAreaInput
                            label="核心客户/示范应用"
                            value={firstText(policyHistory, ['核心客户/示范应用', '核心客户', '示范应用'])}
                            placeholder="例如：已服务客户、示范应用单位、典型案例"
                        />
                    </div>
                </div>

                <div className="bg-white border border-adaptive-border rounded-xl shadow-sm p-5 hover:shadow-md transition-shadow">
                    <h3 className="flex items-center gap-2 font-bold text-brand-deep border-b border-adaptive-border-light pb-3 mb-4">
                        <ShieldCheck className="w-4 h-4 text-brand-tech" /> AI专属合规状态
                    </h3>
                    <div className="space-y-3">
                        <SelectInput label="算法备案" value={firstText(aiCompliance, ['算法备案'])} options={['已备案', '已备案（2项）', '申请中', '未办理', '不适用']} />
                        <SelectInput label="大模型备案" value={firstText(aiCompliance, ['大模型备案'])} options={['已备案', '申请中', '未办理', '不适用']} />
                        <SelectInput label="生成式AI服务登记" value={firstText(aiCompliance, ['生成式AI服务登记'])} options={['已登记', '申请中', '未办理', '不适用']} />
                        <SelectInput label="数据安全评估" value={firstText(aiCompliance, ['数据安全评估', '数据安全等级'])} options={['已通过认证', '评估中', '未办理', '不适用']} />
                        <SelectInput label="数字人直播合规备案" value={firstText(aiCompliance, ['数字人直播合规备案'])} options={['已备案', '申请中', '未办理', '不适用']} />
                        <SelectInput label="AI伦理审查" value={firstText(aiCompliance, ['AI伦理审查'])} options={['已启动', '未启动', '不适用']} />
                    </div>
                </div>
            </div>

            <div className="space-y-6">
                <div className="bg-brand-tech/5 border border-brand-tech/20 rounded-xl shadow-sm p-5 hover:shadow-md transition-shadow relative overflow-hidden">
                    <div className="absolute top-0 right-0 w-32 h-32 bg-brand-tech/10 rounded-full blur-3xl"></div>
                    <h3 className="flex items-center gap-2 font-bold text-brand-deep border-b border-brand-tech/20 pb-3 mb-4 relative z-10">
                        <Zap className="w-4 h-4 text-brand-tech" /> OPC企业与路线图
                    </h3>
                    <div className="space-y-4 relative z-10">
                        <SelectInput
                            label="是否 OPC 企业"
                            value={normalizeOpcValue(firstText(opcInfo, ['是否 OPC 企业', '是否OPC企业']))}
                            options={[
                                { value: 'yes', label: '是（极微型科技组织）' },
                                { value: 'no', label: '否' },
                            ]}
                            selectClassName="w-full bg-white border border-brand-tech/30 rounded-lg px-3 py-2 text-sm text-brand-tech font-bold focus:outline-none focus:border-brand-tech focus:ring-1 focus:ring-brand-tech transition-all"
                        />
                        <div className="grid grid-cols-2 gap-2">
                            <TextInput
                                label="团队规模 *"
                                type="number"
                                value={firstText(opcInfo, ['团队规模'])}
                                inputClassName={whiteInputClass}
                                icon={<Users className="w-3 h-3" />}
                            />
                            <SelectInput
                                label="OPC创业阶段 *"
                                value={firstText(opcInfo, ['OPC创业阶段'])}
                                options={['种子期', '初创期', '发展期']}
                                selectClassName={whiteInputClass}
                            />
                        </div>
                        <SelectInput
                            label="入驻OPC社区"
                            value={firstText(opcInfo, ['入驻OPC社区'])}
                            options={['上海徐汇智算OPC社区', '深圳前海梦工场', '未入驻']}
                            selectClassName={whiteInputClass}
                            icon={<Briefcase className="w-3 h-3" />}
                        />
                        <div>
                            <label className="block text-xs font-bold text-adaptive-text-muted mb-1.5 pl-1">AI技术方向 *</label>
                            <div data-field-label="AI技术方向" className="flex flex-col gap-2 bg-white border border-adaptive-border rounded-lg p-2 max-h-32 overflow-y-auto">
                                {['大模型/智能体', 'AI+工具/开发生态', 'AI内容创作 (AIGC)', 'AI+医疗/制造'].map((option) => (
                                    <label key={option} className="flex items-center gap-2 text-sm text-adaptive-text">
                                        <input type="checkbox" defaultChecked={aiDirections.has(option)} className="rounded text-brand-tech" /> {option}
                                    </label>
                                ))}
                            </div>
                        </div>
                        <TextInput
                            label="AI产品/服务类型"
                            value={firstText(opcInfo, ['AI产品/服务类型'])}
                            placeholder="一句话描述核心产品"
                            inputClassName={whiteInputClass}
                        />
                        <SelectInput
                            label="算力使用情况"
                            value={firstText(opcInfo, ['算力使用情况'])}
                            options={['租用云算力', '自建轻量级服务器', '使用政策算力券抵扣', '无高频算力需求']}
                            selectClassName={whiteInputClass}
                        />
                        <TextInput
                            label="已获 OPC 补贴 (折合万元)"
                            value={firstText(opcInfo, ['已获 OPC 补贴 (折合万元)', '已获OPC补贴'])}
                            placeholder="例如：算力券15万，模型券5万"
                            inputClassName={whiteInputClass}
                        />
                    </div>
                </div>
            </div>
        </div>
    );
}
