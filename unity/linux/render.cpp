// Standalone dispatch of the original Unity Draw kernel. One process per scene.
#include <vulkan/vulkan.hpp>
#include <chrono>
#include <fstream>
#include <iostream>
#include <vector>
#include <cstring>
#include <cmath>
#include <algorithm>
using namespace vk;
using Clock = std::chrono::steady_clock;
using Stage = PipelineStageFlagBits;
using Access = AccessFlagBits;
using Usage = BufferUsageFlagBits;
using Mem = MemoryPropertyFlagBits;
using Layout = ImageLayout;
using Desc = DescriptorType;
constexpr auto compute = ShaderStageFlagBits::eCompute;
constexpr auto host = Mem::eHostVisible | Mem::eHostCoherent;

struct Params {
    float eye[4], aim[4], sun[4], lens[4], climate[4];
    int count, index, samples, calibrated;
};
static_assert(sizeof(Params)==96);

std::vector<uint32_t> readFile(const char *file) {
    std::ifstream f(file, std::ios::binary|std::ios::ate);
    if (!f || f.tellg()<=0 || f.tellg()%4) throw std::runtime_error(file);
    std::vector<uint32_t> words(f.tellg()/4);
    f.seekg(0);
    if (!f.read(reinterpret_cast<char*>(words.data()),words.size()*4)) throw std::runtime_error(file);
    return words;
}
struct BufferData {
    UniqueDeviceMemory memory;
    UniqueBuffer buffer;
    DeviceSize bytes;
    DescriptorBufferInfo info() const {return {*buffer,0,bytes};}
};
struct Texture {
    UniqueDeviceMemory memory;
    UniqueImage image;
    UniqueImageView view;
};
struct Gpu {
    Device dev;
    PhysicalDeviceMemoryProperties props;
    Queue queue;
    CommandBuffer cmd;
    UniqueDeviceMemory alloc(MemoryRequirements req, MemoryPropertyFlags wanted) {
        for (uint32_t i=0; i<props.memoryTypeCount; ++i)
            if ((req.memoryTypeBits & (1u<<i)) && (props.memoryTypes[i].propertyFlags&wanted)==wanted)
                return dev.allocateMemoryUnique({req.size,i});
        throw std::runtime_error("No suitable Vulkan memory type");
    }
    BufferData buffer(DeviceSize bytes, BufferUsageFlags usage, MemoryPropertyFlags flags) {
        auto b=dev.createBufferUnique({{},bytes,usage});
        auto req=dev.getBufferMemoryRequirements(*b);
        if(usage==Usage::eTransferDst && flags==host) {
            // Prefer cached readback buffers. Default host-visible memory on
            // discrete GPUs is often write-combined and slow to read.
            const auto cached=host | Mem::eHostCached;
            for(uint32_t i=0;i<props.memoryTypeCount;i++) {
                if((req.memoryTypeBits & (1u<<i)) &&
                   (props.memoryTypes[i].propertyFlags & cached)==cached) {
                    flags=cached;
                    break;
                }
            }
        }
        auto mem=alloc(req,flags);
        dev.bindBufferMemory(*b,*mem,0);
        return {std::move(mem),std::move(b),bytes};
    }
    void begin() {
        cmd.reset();
        cmd.begin({CommandBufferUsageFlagBits::eOneTimeSubmit});
    }
    void submit() {
        cmd.end();
        SubmitInfo info;
        info.setCommandBuffers(cmd);
        queue.submit(info);
        queue.waitIdle();
    }
    BufferData upload(const char *file) {
        std::ifstream stream(file,std::ios::binary|std::ios::ate);
        if(!stream || stream.tellg()<=0) throw std::runtime_error(file);
        auto b=buffer(stream.tellg(),Usage::eTransferSrc,host);
        stream.seekg(0);
        stream.read(static_cast<char*>(dev.mapMemory(*b.memory,0,b.bytes)),b.bytes);
        dev.unmapMemory(*b.memory);
        if(!stream) throw std::runtime_error(file);
        return b;
    }
    BufferData storage(const char *file) {
        auto src=upload(file);
        auto dst=buffer(src.bytes,Usage::eTransferDst|Usage::eStorageBuffer,Mem::eDeviceLocal);
        begin();
        cmd.copyBuffer(*src.buffer,*dst.buffer,BufferCopy(0,0,src.bytes));
        cmd.pipelineBarrier(Stage::eTransfer,Stage::eComputeShader,{},
                            MemoryBarrier(Access::eTransferWrite,Access::eShaderRead),{},{});
        submit();
        return dst;
    }
    Texture texture(const char *file,uint32_t w) {
        auto stage=upload(file);
        if(stage.bytes!=5ull*w*w) throw std::runtime_error("Bad HDR dimensions");
        auto format=Format::eR16G16B16A16Sfloat;
        auto image=dev.createImageUnique({{},ImageType::e2D,format,{w,w/2,1},2,1,
            SampleCountFlagBits::e1,ImageTiling::eOptimal,ImageUsageFlagBits::eSampled|ImageUsageFlagBits::eTransferDst});
        auto mem=alloc(dev.getImageMemoryRequirements(*image),Mem::eDeviceLocal);
        dev.bindImageMemory(*image,*mem,0);
        ImageSubresourceRange range(ImageAspectFlagBits::eColor,0,2,0,1);
        auto view=dev.createImageViewUnique({{},*image,ImageViewType::e2D,format,{},range});
        begin();
        ImageMemoryBarrier barrier({},Access::eTransferWrite,Layout::eUndefined,Layout::eTransferDstOptimal,
                                   VK_QUEUE_FAMILY_IGNORED,VK_QUEUE_FAMILY_IGNORED,*image,range);
        cmd.pipelineBarrier(Stage::eTopOfPipe,Stage::eTransfer,{},{},{},barrier);
        for(uint32_t level=0;level<2;level++){
            BufferImageCopy copy(level?4ull*w*w:0,0,0,{ImageAspectFlagBits::eColor,level,0,1},{},
                                 {w>>level,(w/2)>>level,1});
            cmd.copyBufferToImage(*stage.buffer,*image,Layout::eTransferDstOptimal,copy);
        }
        barrier.setOldLayout(Layout::eTransferDstOptimal).setNewLayout(Layout::eShaderReadOnlyOptimal)
               .setSrcAccessMask(Access::eTransferWrite).setDstAccessMask(Access::eShaderRead);
        cmd.pipelineBarrier(Stage::eTransfer,Stage::eComputeShader,{},{},{},barrier);
        submit();
        return {std::move(mem),std::move(image),std::move(view)};
    }
};

int main(int argc, char **argv) try {
    const bool stream = argc==3 && std::strcmp(argv[2],"--stereo")==0;
    if (argc!=2 && !stream) throw std::runtime_error("Expected panorama width [--stereo]");
    const auto width=uint32_t(std::stoul(argv[1]));
    if (width!=4096 && width!=16384) throw std::runtime_error("Unsupported panorama width");
    ApplicationInfo app("UAV daylight",1,nullptr,0,VK_API_VERSION_1_1);
    auto instance=createInstanceUnique({{},&app});
    PhysicalDevice adapter;
    for(auto p:instance->enumeratePhysicalDevices()) {
        if(p.getProperties().vendorID==0x10de && p.getProperties().deviceType==PhysicalDeviceType::eDiscreteGpu) {
            adapter=p; break;
        }
    }
    if(!adapter) throw std::runtime_error("No discrete NVIDIA Vulkan GPU");
    auto props=adapter.getProperties();
    std::cout<<"device "<<props.deviceName.data()<<std::endl;
    auto families=adapter.getQueueFamilyProperties();
    uint32_t family=0;
    while(family<families.size() && !(families[family].queueFlags&QueueFlagBits::eCompute)) family++;
    if(family==families.size()) throw std::runtime_error("No compute queue");
    float priority=1;
    DeviceQueueCreateInfo queueInfo({},family,1,&priority);
    auto device=adapter.createDeviceUnique({{},1,&queueInfo});
    auto pool=device->createCommandPoolUnique({CommandPoolCreateFlagBits::eResetCommandBuffer,family});
    auto cmd=device->allocateCommandBuffers({*pool,CommandBufferLevel::ePrimary,1}).front();
    Gpu gpu{*device,adapter.getMemoryProperties(),device->getQueue(family,0),cmd};
    auto solids=gpu.storage("solids.bin"), nodes=gpu.storage("nodes.bin");
    if (width>props.limits.maxImageDimension2D)
        throw std::runtime_error("GPU texture limit exceeded. Try --glass legacy");
    auto street=gpu.texture("street.bin",width), inside=gpu.texture("inside.bin",2048);
    SamplerCreateInfo sampling({},Filter::eLinear,Filter::eLinear,SamplerMipmapMode::eLinear);
    sampling.setAddressModeV(SamplerAddressMode::eClampToEdge).setMaxLod(1);
    auto sampler=device->createSamplerUnique(sampling);
    const Desc types[]={Desc::eStorageBuffer,Desc::eStorageBuffer,Desc::eSampledImage,
                        Desc::eSampledImage,Desc::eSampler,Desc::eStorageBuffer};
    std::vector<DescriptorSetLayoutBinding> bindings;
    for(uint32_t i=0;i<6;i++) bindings.emplace_back(i,types[i],1,compute);
    auto setLayout=device->createDescriptorSetLayoutUnique({{},bindings});
    std::array<DescriptorPoolSize,3> counts{{{Desc::eStorageBuffer,3},{Desc::eSampledImage,2},{Desc::eSampler,1}}};
    auto descriptors=device->createDescriptorPoolUnique({{},1,counts});
    auto set=device->allocateDescriptorSets({*descriptors,*setLayout}).front();
    PushConstantRange push(compute,0,sizeof(Params));
    auto layout=device->createPipelineLayoutUnique({{},*setLayout,push});
    auto code=readFile("draw.spv");
    auto module=device->createShaderModuleUnique({{},code.size()*4,code.data()});
    PipelineShaderStageCreateInfo shader({},compute,*module,"Draw");
    auto pipeline=device->createComputePipelineUnique(nullptr,{{},shader,*layout}).value;
    uint32_t w,h;
    int repeats;
    Params p{};
    p.count=int(nodes.bytes/32);
    int frame=0;
    while(std::cin>>w>>h>>p.samples>>repeats) {
        if(!w || !h || uint64_t(w)*h>props.limits.maxStorageBufferRange/16 ||
           p.samples<1 || repeats<1) throw std::runtime_error("Invalid job dimensions");
        for(auto xyz:{p.eye,p.aim,p.sun}) for(int i=0;i<3;i++) std::cin>>xyz[i];
        p.lens[0]=float(w); p.lens[1]=float(h);
        std::cin>>p.lens[2]>>p.lens[3];
        for(float &v:p.climate) std::cin>>v;
        if(!(std::cin>>p.calibrated)) throw std::runtime_error("Invalid camera");
        if(stream && (w!=960 || h!=540 || repeats!=1 || p.calibrated!=1 ||
                     !(std::cin>>p.eye[3]>>p.aim[3]>>p.sun[3])))
            throw std::runtime_error("Invalid stereo camera or up vector");
        auto out=gpu.buffer(w*h*16ull,Usage::eStorageBuffer|Usage::eTransferSrc,Mem::eDeviceLocal);
        auto cpu=gpu.buffer(out.bytes,Usage::eTransferDst,host);
        auto a=solids.info(),b=nodes.info(),c=out.info();
        DescriptorImageInfo env({},*street.view,Layout::eShaderReadOnlyOptimal);
        DescriptorImageInfo room({},*inside.view,Layout::eShaderReadOnlyOptimal);
        DescriptorImageInfo linear(*sampler);
        std::array<WriteDescriptorSet,6> writes{{
            {set,0,0,1,types[0],nullptr,&a},{set,1,0,1,types[1],nullptr,&b},
            {set,2,0,1,types[2],&env},{set,3,0,1,types[3],&room},
            {set,4,0,1,types[4],&linear},{set,5,0,1,types[5],nullptr,&c}}};
        device->updateDescriptorSets(writes,{});
        const int samples=p.samples;
        for(int rep=(stream && frame>0 ? 0 : -1);rep<repeats;rep++) {
            p.samples=rep<0?1:samples;
            auto start=Clock::now();
            for(int first=0; first<p.samples; first+=8){
                gpu.begin();
                cmd.bindPipeline(PipelineBindPoint::eCompute,*pipeline);
                cmd.bindDescriptorSets(PipelineBindPoint::eCompute,*layout,0,set,{});
                for(p.index=first;p.index<std::min(first+8,p.samples);p.index++){
                    if(p.index) cmd.pipelineBarrier(Stage::eComputeShader,Stage::eComputeShader,{},
                        MemoryBarrier(Access::eShaderWrite,Access::eShaderRead|Access::eShaderWrite),{},{});
                    cmd.pushConstants(*layout,compute,0,sizeof(p),&p);
                    cmd.dispatch((w+7)/8,(h+7)/8,1);
                }
                if(first+8>=p.samples) {
                    cmd.pipelineBarrier(Stage::eComputeShader,Stage::eTransfer,{},
                        MemoryBarrier(Access::eShaderWrite,Access::eTransferRead),{},{});
                    cmd.copyBuffer(*out.buffer,*cpu.buffer,BufferCopy(0,0,out.bytes));
                    cmd.pipelineBarrier(Stage::eTransfer,Stage::eHost,{},
                        MemoryBarrier(Access::eTransferWrite,Access::eHostRead),{},{});
                }
                gpu.submit();
            }
            double ms=std::chrono::duration<double,std::milli>(Clock::now()-start).count();
            std::cout<<(rep<0?"warmup ":"render ")<<frame<<" "<<ms<<std::endl;
        }
        if(stream) {
            // Reuse a single scene and transfer exactly one packed BGR frame per request.
            // Vulkan scanlines start at the bottom in this shader.
            // The coherent Vulkan mapping may be uncached. Copy it linearly before
            // reading each RGB triple in reverse order on the CPU.
            std::vector<float> src(w*h*4);
            std::memcpy(src.data(),device->mapMemory(*cpu.memory,0,cpu.bytes),cpu.bytes);
            device->unmapMemory(*cpu.memory);
            std::vector<unsigned char> bgr(w*h*3);
            for(uint32_t y=0;y<h;y++) for(uint32_t x=0;x<w;x++) for(uint32_t c=0;c<3;c++) {
                float val=src[((h-1-y)*w+x)*4+2-c];
                if(!std::isfinite(val)) throw std::runtime_error("Non-finite stereo image");
                bgr[(y*w+x)*3+c]=static_cast<unsigned char>(std::clamp(val*255.f+.5f,0.f,255.f));
            }
            std::cout.write(reinterpret_cast<const char*>(bgr.data()),bgr.size()).flush();
            if(!std::cout) throw std::runtime_error("Stereo output closed");
            ++frame;
            continue;
        }
        std::ofstream file(std::to_string(frame++)+".raw",std::ios::binary);
        file.write(static_cast<const char*>(device->mapMemory(*cpu.memory,0,cpu.bytes)),cpu.bytes);
        device->unmapMemory(*cpu.memory);
        file.close();
        if(!file) throw std::runtime_error("Cannot save frame");
    }
} catch(const std::exception &error) {
    std::cerr<<error.what()<<std::endl;
    return 1;
}
