import { useLayoutEffect, useRef, useState } from "react";
import { Combobox, useCombobox } from "@mantine/core";
import { Check, ChevronDown } from "@gravity-ui/icons";
import type { CSSProperties } from "react";

export interface SelectOption {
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

type InlineSelectProps = (
    | { multiple?: false; value: string | null; onChange: (value: string) => void }
    | { multiple: true; value: string[]; onChange: (value: string[]) => void; resetValue: string }
) & {
    data: SelectDatum[];
    label?: string;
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
    const grouped = inputSections.length > 0;
    const q = search.trim().toLowerCase();
    const match = (option: string | SelectOption) => norm(option).label.toLowerCase().includes(q);

    // every option flattened, for the button label lookup regardless of shape
    const loose = grouped
        ? data.filter((datum): datum is string | SelectOption => !isSection(datum)).map(norm)
        : [];
    const allOpts = grouped
        ? [...loose, ...inputSections.flatMap((section) => section.options.map(norm))]
        : data.filter((datum): datum is string | SelectOption => !isSection(datum)).map(norm);
    const currentValue = multiple === true ? (value[0] ?? props.resetValue) : value;
    const current = allOpts.find((o) => o.value === currentValue);

    // while searching keep a section whose group name matches (show all its
    // options), otherwise filter its options; drop sections left empty
    const sections = grouped
        ? inputSections
              .map((s) => {
                  const groupHit = q !== "" && s.group !== "" && s.group.toLowerCase().includes(q);
                  const options = (groupHit ? s.options : s.options.filter(match)).map(norm);
                  return { ...s, options };
              })
              .filter((s) => s.options.length > 0)
        : null;
    const looseShown = q ? loose.filter(match) : loose;
    const flat = grouped ? null : q ? allOpts.filter(match) : allOpts;
    const nothing = grouped
        ? (sections?.length ?? 0) + looseShown.length === 0
        : (flat?.length ?? 0) === 0;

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

    return (
        <Combobox
            store={combobox}
            position="bottom-start"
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
                    {label != null && label !== "" && <span className="gsel__label">{label}</span>}
                    <span className={`gsel__text${current ? "" : " gsel__text_empty"}`}>
                        {current?.label ?? placeholder}
                        {multiple === true && value.length > 1 && ` +${value.length - 1}`}
                    </span>
                    <ChevronDown width={14} height={14} className="gsel__chev" />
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
                            {nothing && <Combobox.Empty>Nothing found</Combobox.Empty>}
                            {grouped && looseShown.map(renderOption)}
                            {grouped
                                ? sections?.map((s) => (
                                      <Combobox.Group
                                          key={s.id ?? s.group}
                                          label={
                                              <span
                                                  className={`gsel__grp gsel__grp_${s.kind ?? "neutral"}`}
                                              >
                                                  {s.group}
                                              </span>
                                          }
                                      >
                                          {s.options.map(renderOption)}
                                      </Combobox.Group>
                                  ))
                                : flat?.map(renderOption)}
                        </Combobox.Options>
                    </>
                )}
            </Combobox.Dropdown>
        </Combobox>
    );
}
