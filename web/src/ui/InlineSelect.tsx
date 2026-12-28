import { useLayoutEffect, useRef, useState } from "react";
import { Combobox, useCombobox } from "@mantine/core";
import { Check, ChevronDown } from "@gravity-ui/icons";
import type { CSSProperties, ReactNode } from "react";

export interface SelectOption {
    disabled?: boolean;
    value: string;
    label: string;
}

export interface SelectSection {
    id?: string | number;
    group: string;
    kind?: string;
    options: Array<string | SelectOption>;
}

type SelectDatum = string | SelectOption | SelectSection;

const norm = (option: string | SelectOption): SelectOption =>
    typeof option === "string" ? { value: option, label: option } : option;

// grouped data is `[{ group, kind, options: [...] }]`; flat data is a plain
// array of options. Detect the shape so a single component serves both the flat
// account/year filters and the sectioned category picker. Grouped data may also
// carry plain options among the sections — they render loose, above every
// section, which is how a picker offers an escape hatch ("Leave uncategorized")
// next to its real choices.
const isSection = (datum: SelectDatum): datum is SelectSection =>
    typeof datum === "object" && "options" in datum && Array.isArray(datum.options);

// Lower ranks win. Preserve source order for equally strong matches.
function searchRank(label: string, query: string) {
    const text = label.toLowerCase();
    if (text === query) return 0;
    if (text.startsWith(query)) return 1;
    if (text.includes(query)) return 2;

    let cursor = 0;
    for (const char of query) {
        const index = text.indexOf(char, cursor);
        if (index < 0) return Infinity;
        cursor = index + char.length;
    }
    return 3;
}

type InlineSelectProps = (
    | { multiple?: false; value: string | null; onChange: (value: string) => void }
    | { multiple: true; value: string[]; onChange: (value: string[]) => void; resetValue?: string }
) & {
    data: SelectDatum[];
    label?: string;
    leftSection?: ReactNode;
    iconTrigger?: { label: string; icon: ReactNode };
    field?: boolean;
    searchable?: boolean;
    placeholder?: string;
    small?: boolean;
    disabled?: boolean;
    borderless?: boolean;
    fullWidth?: boolean;
    className?: string;
    style?: CSSProperties;
};

/* THE select of this app — every dropdown goes through it and opens the same
 * frosted-glass surface (see .glass in theme.css).
 * The trigger is a button (value + chevron hugging, auto width); `field` turns
 * it into a full-width form row with the label inside the border (dialog
 * forms), `borderless` drops the border for table rows, `small` is the compact
 * 24px size, search is enabled by default. Pass
 * grouped data (`[{ group, kind, options }]`) to render labelled sections. */
export default function InlineSelect(props: InlineSelectProps) {
    const { value, onChange, multiple } = props;
    const {
        iconTrigger,
        data,
        label,
        field = false,
        searchable = true,
        placeholder = "—",
        small = false,
        disabled = false,
        borderless = false,
        fullWidth = false,
        className = "",
        style,
    } = props;
    const [search, setSearch] = useState("");
    const optionsRef = useRef<HTMLDivElement>(null);
    const combobox = useCombobox({
        onDropdownOpen: (source) => {
            // Avoid covering the list with a virtual keyboard on touch devices.
            if (
                searchable &&
                (source === "keyboard" || !window.matchMedia("(pointer: coarse)").matches)
            ) {
                combobox.focusSearchInput();
            }
        },
        onDropdownClose: () => {
            combobox.resetSelectedOption();
            setSearch("");
        },
    });

    const inputSections = data.filter(isSection);
    const q = search.trim().toLowerCase();
    const loose = data
        .filter((datum): datum is string | SelectOption => !isSection(datum))
        .map(norm);
    const allOpts = [...loose, ...inputSections.flatMap((section) => section.options.map(norm))];
    function selectedValue() {
        return multiple === true ? (value[0] ?? props.resetValue) : value;
    }

    const currentValue = selectedValue();
    const current = allOpts.find((o) => o.value === currentValue);

    // Keep groups intact, ranking each by its best option. A group name
    // match also reveals its remaining options after direct label hits.
    function rankedOptions() {
        const blocks: { section?: SelectSection; options: SelectOption[]; rank: number }[] = [];
        for (const option of loose) {
            const rank = q ? searchRank(option.label, q) : 0;
            if (rank !== Infinity) blocks.push({ options: [option], rank });
        }
        for (const section of inputSections) {
            if (!q) {
                if (section.options.length)
                    blocks.push({ section, options: section.options.map(norm), rank: 0 });
                continue;
            }
            const groupHit = searchRank(section.group, q) !== Infinity;
            const matches = section.options
                .map(norm)
                .map((option) => ({ option, rank: searchRank(option.label, q) }))
                .filter(({ rank }) => groupHit || rank !== Infinity)
                .sort((a, b) => a.rank - b.rank);
            if (matches[0]) {
                blocks.push({
                    section,
                    options: matches.map((m) => m.option),
                    rank: matches[0].rank,
                });
            }
        }
        if (q) blocks.sort((a, b) => a.rank - b.rank);

        return blocks;
    }

    const blocks = rankedOptions();

    const { dropdownOpened, resetSelectedOption, selectFirstOption } = combobox;
    useLayoutEffect(() => {
        const options = optionsRef.current;
        if (!options) return;
        if (q) {
            selectFirstOption();
        } else {
            resetSelectedOption();
            options.querySelector("[data-selected]")?.scrollIntoView({ block: "nearest" });
        }
    }, [dropdownOpened, q, resetSelectedOption, selectFirstOption]);

    const renderOption = (option: SelectOption) => {
        const selected =
            multiple === true && value.length
                ? value.includes(option.value)
                : option.value === currentValue;
        return (
            <Combobox.Option
                key={option.value}
                value={option.value}
                disabled={option.disabled ?? false}
                data-selected={selected || undefined}
                aria-selected={selected}
                className={multiple === true ? "gsel__multi-option" : undefined}
            >
                {multiple === true && (
                    <span>{selected && <Check width={14} height={14} aria-hidden />}</span>
                )}
                {option.label}
            </Combobox.Option>
        );
    };

    function renderTrigger() {
        return iconTrigger ? (
            iconTrigger.icon
        ) : (
            <>
                {props.leftSection}
                {label != null && label !== "" && <span className="gsel__label">{label}</span>}
                <span className={`gsel__text${current ? "" : " gsel__text_empty"}`}>
                    {current?.label ?? placeholder}
                    {multiple === true && value.length > 1 && ` +${value.length - 1}`}
                </span>
                <ChevronDown width={14} height={14} className="gsel__chev" />
            </>
        );
    }
    return (
        <Combobox
            store={combobox}
            position={iconTrigger ? "bottom-end" : "bottom-start"}
            shadow="md"
            offset={4}
            width={field ? "target" : 220}
            onOptionSubmit={(v) => {
                if (multiple === true) {
                    if (v === props.resetValue) onChange([]);
                    else if (value.includes(v)) onChange(value.filter((id) => id !== v));
                    else onChange([...value, v]);
                    return;
                }
                combobox.focusTarget();
                onChange(v);
                combobox.closeDropdown();
            }}
        >
            <Combobox.Target targetType="button">
                <button
                    type="button"
                    aria-label={iconTrigger?.label}
                    title={iconTrigger?.label}
                    disabled={disabled}
                    onKeyDown={(e) => {
                        if (e.key === "Enter") e.stopPropagation();
                    }}
                    className={[
                        "gsel",
                        small && "gsel_s",
                        borderless && "gsel_borderless",
                        fullWidth && "gsel_full",
                        field && "gsel_field",
                        className,
                    ]
                        .filter(Boolean)
                        .join(" ")}
                    style={style}
                    onClick={() => combobox.toggleDropdown()}
                >
                    {renderTrigger()}
                </button>
            </Combobox.Target>
            <Combobox.Dropdown className="gsel__drop">
                {/* the dropdown node stays mounted (hidden) for every instance, so
                    with dozens of row selects the options only render while open */}
                {combobox.dropdownOpened && (
                    <>
                        {searchable && (
                            <Combobox.Search
                                aria-label="Search"
                                onKeyDown={(e) => {
                                    // A picker in a transaction form must not submit the form.
                                    if (e.key === "Enter") {
                                        e.stopPropagation();
                                        if (!e.nativeEvent.isComposing) e.preventDefault();
                                    }
                                }}
                                value={search}
                                onChange={(e) => setSearch(e.currentTarget.value)}
                                placeholder="Search"
                            />
                        )}
                        <Combobox.Options
                            ref={optionsRef}
                            aria-multiselectable={multiple}
                            style={{ maxHeight: 264, overflowY: "auto" }}
                        >
                            {!blocks.length && <Combobox.Empty>Nothing found</Combobox.Empty>}
                            {blocks.map(({ section, options }) =>
                                section ? (
                                    <Combobox.Group
                                        key={section.id ?? section.group}
                                        label={
                                            <span
                                                className={`gsel__grp gsel__grp_${section.kind ?? "neutral"}`}
                                            >
                                                {section.group}
                                            </span>
                                        }
                                    >
                                        {options.map(renderOption)}
                                    </Combobox.Group>
                                ) : (
                                    options.map(renderOption)
                                ),
                            )}
                        </Combobox.Options>
                    </>
                )}
            </Combobox.Dropdown>
        </Combobox>
    );
}
